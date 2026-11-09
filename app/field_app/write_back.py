"""Starting lakebase_to_bronze after a save, so the record reaches bronze within 2 minutes (Q22, Q26)."""


class WriteBack:
    def __init__(self, jobs, job_id: int):
        self._jobs = jobs
        self._job_id = job_id

    def start(self) -> str:
        """Start a run unless one is already queued.

        A queued run hasn't read Lakebase yet, so it will pick this save up: concurrent saves share it.
        A running one may have read already, so a save during it still queues one more.
        """
        active = self._jobs.list_runs(job_id=self._job_id, active_only=True)
        if any(run.state.life_cycle_state.value == "QUEUED" for run in active):
            return "already_queued"
        self._jobs.run_now(job_id=self._job_id)
        return "started"
