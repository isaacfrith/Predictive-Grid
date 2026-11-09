"""The retrain screen: the Champion against a Challenger, and starting ml_train and ml_promote (ADR 0004)."""

JOBS = ("train", "promote")


class Retrain:
    def __init__(self, jobs, train_job_id: int, promote_job_id: int):
        self._jobs = jobs
        self._job_ids = {"train": train_job_id, "promote": promote_job_id}

    def latest(self, kind: str) -> dict | None:
        """The newest run of the job, so the screen can show a retrain or promotion in progress."""
        run = next(iter(self._jobs.list_runs(job_id=self._job_ids[kind], limit=1)), None)
        if run is None:
            return None
        return {"run_id": run.run_id, "state": run.state.life_cycle_state.value,
                "result": run.state.result_state.value if run.state.result_state else None,
                "url": run.run_page_url}

    def active(self, kind: str) -> bool:
        return bool(list(self._jobs.list_runs(job_id=self._job_ids[kind], active_only=True)))

    def start(self, kind: str) -> int:
        return self._jobs.run_now(job_id=self._job_ids[kind]).run_id


def challenger_is_current(comparison: dict, champion_version: str | None) -> bool:
    """A comparison holds a Challenger until it is promoted. Promotion rescores the fleet with the new Champion,
    so a comparison whose Champion isn't the version the fleet is scored with is settled.
    """
    return "challenger" in comparison and comparison.get("champion", {}).get("model_version") == champion_version
