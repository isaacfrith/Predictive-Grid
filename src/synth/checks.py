"""Fail the job if the synthetic data breaks the rules the demo relies on."""

from synth_common import HELD_BACK_SHARE, parse_args, spark_session

FLEET_TOLERANCE = 0.01
PEAK_FACTOR_MEDIAN = (0.5, 0.9)
MAX_OVER_NAMEPLATE_DAYS = 0.05
FAILURE_RATE_BAND = (0.006, 0.010)
MAX_REPLACEMENT_RATE = 0.015
MIN_BATCH_LIFT = 2.0
MIN_AGEING_SKEW = 1.05


def main() -> None:
    args = parse_args()
    spark = spark_session()
    c = args.catalog
    failures = []

    def scalar(sql: str):
        return spark.sql(sql).first()[0]

    def require(description: str, value, ok: bool) -> None:
        print(f"{description}: {value}")
        if not ok:
            failures.append(f"{description}: {value}")

    def require_zero(description: str, sql: str) -> None:
        count = scalar(sql)
        require(description, f"{count:,}", count == 0)

    in_service = scalar(f"SELECT count(*) FROM {c}.bronze.transformer_asset WHERE status = 'in_service'")
    require(
        f"In-service transformers (target {args.fleet_size:,})",
        f"{in_service:,}",
        abs(in_service - args.fleet_size) <= args.fleet_size * FLEET_TOLERANCE,
    )
    require_zero(
        "Assets missing owner, feeder or location",
        f"SELECT count(*) FROM {c}.bronze.transformer_asset "
        "WHERE network_owner IS NULL OR feeder_id IS NULL OR lat IS NULL OR lon IS NULL OR postcode IS NULL",
    )
    require_zero(
        "Duplicate transformer IDs",
        f"SELECT count(*) - count(DISTINCT transformer_id) FROM {c}.bronze.transformer_asset",
    )

    print(
        "Urban and rural Transformers:",
        spark.sql(
            f"SELECT f.urban_rural, count(*) n FROM {c}.truth.fleet_position p "
            f"JOIN {c}.bronze.feeder f USING (feeder_id) GROUP BY 1 ORDER BY 1"
        ).collect(),
    )
    print(
        "In-service Transformers by owner:",
        spark.sql(
            f"SELECT network_owner, count(*) n FROM {c}.bronze.transformer_asset "
            "WHERE status = 'in_service' GROUP BY 1 ORDER BY 1"
        ).collect(),
    )
    median_factor = scalar(f"SELECT percentile_approx(peak_load_factor, 0.5) FROM {c}.bronze.transformer_load_daily")
    require("Median peak load factor", round(median_factor, 3), PEAK_FACTOR_MEDIAN[0] <= median_factor <= PEAK_FACTOR_MEDIAN[1])
    over = scalar(f"SELECT avg(if(hours_over_nameplate > 0, 1.0, 0.0)) FROM {c}.bronze.transformer_load_daily")
    require("Share of transformer-days over nameplate", round(float(over), 4), over <= MAX_OVER_NAMEPLATE_DAYS)

    seasons = spark.sql(
        f"""
        SELECT percentile_approx(if(month(date) IN (12, 1, 2), peak_load_factor, NULL), 0.99) AS summer,
               percentile_approx(if(month(date) IN (6, 7, 8), peak_load_factor, NULL), 0.99) AS winter
        FROM {c}.bronze.transformer_load_daily
        """
    ).first()
    require(
        "Top 1% peak load factor, summer against winter",
        (round(seasons["summer"], 3), round(seasons["winter"], 3)),
        seasons["summer"] > seasons["winter"],
    )

    exposure_years = scalar(f"SELECT count(*) / 365.25 FROM {c}.truth.pole_load_daily")
    failed = scalar(
        f"SELECT count(*) FROM {c}.truth.unit_lifecycle WHERE end_reason = 'failed' OR held_back"
    )
    all_ended = scalar(
        f"SELECT count(*) FROM {c}.truth.unit_lifecycle WHERE end_reason IS NOT NULL OR held_back"
    )
    failure_rate = failed / float(exposure_years)
    replacement_rate = all_ended / float(exposure_years)
    require(
        f"Annual failure rate ({failed:,} failures)",
        round(failure_rate, 5),
        FAILURE_RATE_BAND[0] <= failure_rate <= FAILURE_RATE_BAND[1],
    )
    require("Annual all-cause replacement rate", round(replacement_rate, 5), replacement_rate <= MAX_REPLACEMENT_RATE)

    reverse_share = scalar(
        f"""
        SELECT avg(if(driver_reverse_flow > 1, 1.0, 0.0)) FROM {c}.truth.transformer_hazard
        WHERE month = (SELECT max(month) FROM {c}.truth.transformer_hazard)
        """
    )
    print(f"Share of Transformers above the reverse-flow threshold: {float(reverse_share):.3f}")
    print(
        "Failure modes:",
        spark.sql(f"SELECT failure_mode, count(*) n FROM {c}.truth.unit_lifecycle WHERE failure_mode IS NOT NULL GROUP BY 1 ORDER BY 2 DESC").collect(),
    )
    skew = scalar(
        f"""
        WITH latest AS (
          SELECT transformer_id, max_by(driver_ageing, month) AS driver_ageing
          FROM {c}.truth.transformer_hazard GROUP BY transformer_id
        )
        SELECT avg(if(u.end_reason = 'failed' OR u.held_back, l.driver_ageing, NULL)) / avg(l.driver_ageing)
        FROM latest l JOIN {c}.truth.unit_lifecycle u USING (transformer_id)
        """
    )
    require("Failed Transformers' ageing driver against the fleet", round(float(skew), 3), skew >= MIN_AGEING_SKEW)

    batch = spark.sql(
        f"""
        SELECT u.in_batch, count(*) AS units,
               sum(if(u.end_reason = 'failed' OR u.held_back, 1, 0)) AS failures
        FROM {c}.truth.unit_lifecycle u
        JOIN {c}.truth.fleet_position p ON u.transformer_id = concat('T-', lpad(cast(p.position + 1 AS STRING), 6, '0'))
        WHERE year(u.install_date) BETWEEN 2005 AND 2013
        GROUP BY u.in_batch
        """
    ).toPandas().set_index("in_batch")
    print(f"Bad Batch against same-era Transformers:\n{batch}")
    batch_rate = batch.loc[True, "failures"] / batch.loc[True, "units"]
    peer_rate = batch.loc[False, "failures"] / batch.loc[False, "units"]
    require(
        "Bad Batch failure lift against same-era Transformers",
        round(batch_rate / peer_rate, 2) if peer_rate else "no peer failures",
        peer_rate == 0 or batch_rate / peer_rate >= MIN_BATCH_LIFT,
    )
    batch_units = batch.loc[True, "units"]
    require("Bad Batch Transformers", f"{batch_units:,}", abs(batch_units - args.fleet_size * 0.10) <= args.fleet_size * 0.01)

    held = scalar(f"SELECT count(*) FROM {c}.bronze.held_back_work_event")
    expected_held = round(args.fleet_size * HELD_BACK_SHARE)
    require(f"Held-back records (target {expected_held})", held, held == expected_held)
    require_zero(
        "Held-back transformers not shown in service",
        f"SELECT count(*) FROM {c}.bronze.held_back_work_event h "
        f"LEFT JOIN {c}.bronze.transformer_asset a USING (transformer_id) "
        "WHERE a.status IS DISTINCT FROM 'in_service'",
    )
    require_zero(
        "Held-back faults visible in the history",
        f"SELECT count(*) FROM {c}.bronze.work_event_history e "
        f"JOIN {c}.bronze.held_back_work_event h USING (transformer_id) "
        "WHERE lower(e.event_type) IN ('fault', 'replacement')",
    )

    require_zero(
        "Failures without a replacement that was due",
        f"""
        SELECT count(*) FROM {c}.truth.unit_lifecycle u
        WHERE u.end_reason = 'failed' AND u.replacement_date <= DATE'{args.history_end}'
          AND NOT EXISTS (
            SELECT 1 FROM {c}.bronze.work_event_history e
            WHERE e.transformer_id = u.transformer_id AND lower(e.event_type) = 'replacement')
        """,
    )
    require_zero(
        "Events before install",
        f"SELECT count(*) FROM {c}.bronze.work_event_history e "
        f"JOIN {c}.bronze.transformer_asset a USING (transformer_id) WHERE to_date(e.event_ts) < a.install_date",
    )
    require_zero(
        "Events for unknown transformers",
        f"SELECT count(*) FROM {c}.bronze.work_event_history e "
        f"LEFT ANTI JOIN {c}.bronze.transformer_asset a USING (transformer_id)",
    )

    mess = spark.sql(
        f"""
        SELECT count(*) AS events, count(*) - count(DISTINCT event_id) AS duplicates,
               sum(if(event_type = 'inspecton', 1, 0)) AS typos,
               sum(if(event_type != lower(event_type), 1, 0)) AS cased_types,
               sum(if(lower(event_type) IN ('inspection', 'inspecton') AND overall_condition IS NULL, 1, 0)) AS missing_ratings,
               sum(if(entered_at > event_ts + INTERVAL 1 DAY, 1, 0)) AS late_entries
        FROM {c}.bronze.work_event_history
        """
    ).first()
    print(f"Planted mess: {mess.asDict()}")
    for name in ("duplicates", "cased_types", "missing_ratings", "late_entries"):
        if not mess[name]:
            failures.append(f"No planted {name}")

    spans = spark.sql(
        f"SELECT count(*) AS spans, max(length_m) AS longest FROM {c}.bronze.line_span"
    ).first()
    require("Longest span in metres", round(spans["longest"]), spans["longest"] <= 300)
    for table in ("bronze.pole", "bronze.line_span"):
        print(f"{table} status:", spark.sql(f"SELECT replace_status, count(*) n FROM {c}.{table} GROUP BY 1 ORDER BY 1").collect())
    require_zero(
        "Fleet positions without a pole",
        f"SELECT count(*) FROM {c}.truth.fleet_position p LEFT ANTI JOIN {c}.bronze.pole b USING (pole_id)",
    )
    meters = scalar(f"SELECT count(*) FROM {c}.bronze.customer_meter")
    require("Customer meters", f"{meters:,}", meters > 0)
    reads = scalar(f"SELECT count(*) FROM {c}.bronze.meter_reading_30min_sample")
    require("Sample meter reads", f"{reads:,}", reads > 0)
    storm = scalar(
        f"SELECT count(*) / count(DISTINCT grid_cell) / (datediff(max(date), min(date)) / 365.25) FROM {c}.bronze.storm_day"
    )
    require("Storm days per cell per year", round(float(storm), 1), 5 <= storm <= 30)

    if failures:
        raise RuntimeError("Synthetic data checks failed:\n" + "\n".join(failures))


if __name__ == "__main__":
    main()
