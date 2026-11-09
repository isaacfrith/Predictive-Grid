"""Starting lakebase_to_bronze after a save, so the record reaches bronze within 2 minutes (Q22, Q26)."""


class WriteBack:
    def __init__(self, jobs, job_id: int):
        self._jobs = jobs
        self._job_id = job_id

    def start(self) -> tuple[str, int]:
        """Start a run unless one is already queued, and return the run that will carry this save.

        A queued run hasn't read Lakebase yet, so it will pick this save up: concurrent saves share it.
        A running one may have read already, so a save during it still queues one more.
        """
        active = self._jobs.list_runs(job_id=self._job_id, active_only=True)
        queued = next((run for run in active if run.state.life_cycle_state.value == "QUEUED"), None)
        if queued:
            return "already_queued", queued.run_id
        return "started", self._jobs.run_now(job_id=self._job_id).run_id

    def status(self, run_id: int) -> dict | None:
        """Whether the save carried by this run has reached bronze, or None if it isn't a write-back run."""
        run = self._jobs.get_run(run_id)
        if run.job_id != self._job_id:
            return None
        result = run.state.result_state.value if run.state.result_state else None
        return {"reached_bronze": result == "SUCCESS", "state": run.state.life_cycle_state.value, "result": result}
