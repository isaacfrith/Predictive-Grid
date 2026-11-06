"""Clean Energy Regulator small-scale solar installations and capacity by postcode."""

import io
import re

import pandas as pd

from common import fetch_raw, http_get, parse_args, save_table

BASE_URL = "https://cer.gov.au/document"
INSTALLATIONS_URL = f"{BASE_URL}/sres-postcode-data-installations-2011-to-present-and-totals"
CAPACITY_URL = f"{BASE_URL}/sres-postcode-data-capacity-2011-to-present-and-totals"
POSTCODE_COLUMN = "Small Unit Installation Postcode"
# Installs before 2011 are published as one total, which becomes an opening balance in this month.
OPENING_BALANCE_MONTH = pd.Timestamp("2010-12-01")


def parse_sheet(content: bytes, value_name: str) -> pd.DataFrame:
    sheet = pd.read_excel(io.BytesIO(content), sheet_name="SGU-Solar", header=None)
    header_row = sheet.index[sheet[0] == POSTCODE_COLUMN][0]
    sheet.columns = sheet.loc[header_row]
    sheet = sheet.loc[header_row + 1 :]
    sheet = sheet[pd.to_numeric(sheet[POSTCODE_COLUMN], errors="coerce").between(3000, 3999)]

    rows = []
    for column in sheet.columns[1:]:
        month_match = re.match(r"^([A-Z][a-z]{2} \d{4}) - ", str(column))
        if month_match:
            month = pd.to_datetime(month_match.group(1), format="%b %Y")
        elif str(column).startswith("Historic"):
            month = OPENING_BALANCE_MONTH
        else:
            continue  # Row totals
        rows.append(
            pd.DataFrame(
                {
                    "postcode": sheet[POSTCODE_COLUMN].astype(int).astype(str),
                    "month": month,
                    value_name: pd.to_numeric(sheet[column], errors="coerce").fillna(0).astype(float),
                }
            )
        )
    return pd.concat(rows)


def parse(installations: bytes, capacity: bytes) -> pd.DataFrame:
    merged = parse_sheet(installations, "installations").merge(
        parse_sheet(capacity, "capacity_kw"), on=["postcode", "month"], how="outer"
    )
    merged[["installations", "capacity_kw"]] = merged[["installations", "capacity_kw"]].fillna(0)
    merged["month"] = merged["month"].dt.date
    return merged.sort_values(["postcode", "month"])


def main() -> None:
    args = parse_args()
    installations = fetch_raw(args, "cer/installations.xlsx", lambda: http_get(INSTALLATIONS_URL))
    capacity = fetch_raw(args, "cer/capacity.xlsx", lambda: http_get(CAPACITY_URL))
    save_table(parse(installations, capacity), f"{args.catalog}.ref.postcode_solar", "cer", CAPACITY_URL)


if __name__ == "__main__":
    main()
