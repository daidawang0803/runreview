from __future__ import annotations

import argparse
from contextlib import contextmanager
import logging
import os
import socket
from threading import Event, Thread
from time import sleep

from sqlalchemy.exc import OperationalError

from .agent import FakeProvider, Investigation, MAX_CALLS, OpenAIProvider, Toolbox, investigate
from .comparison import Evidence, compare
from .contracts import Registry, RuleSet
from .queue import Lease, LostLease, Queue
from .reporting import Finding, build_report
from .repository import Repository
from .settings import Settings

log = logging.getLogger(__name__)


class Worker:
    def __init__(self, repository: Repository, owner: str | None = None):
        self.repo = repository
        self.queue = Queue(repository)
        self.owner = owner or f"{socket.gethostname()}:{os.getpid()}"

    @contextmanager
    def heartbeat(self, lease: Lease):
        done = Event()

        def renew():
            delay = min(15, self.repo.settings.lease_seconds / 3)
            while not done.wait(delay):
                try:
                    self.queue.renew(lease)
                except LostLease:
                    return
                except OperationalError:
                    log.warning("Lease renewal temporarily unavailable for review %s", lease.review_id)

        thread = Thread(target=renew, daemon=True)
        thread.start()
        try:
            yield
        finally:
            done.set()
            thread.join()

    def advance(self, lease: Lease) -> None:
        if lease.step == "compare":
            (baseline, candidate), fingerprints = self.queue.inputs(lease)
            comparison = compare(
                candidate, baseline, RuleSet.model_validate(lease.snapshot["rules"]),
                Registry.model_validate(lease.snapshot["registry"]), sample_splits=fingerprints,
                predictions=self.queue.predictions(lease),
                complete_slices=lease.snapshot.get("complete_slices", False),
                allow_aggregate_comparison=lease.snapshot.get("allow_aggregate_comparison", False),
            )
            self.queue.checkpoint(lease, comparison.model_dump(mode="json"), "investigate", comparison.evidence)
        elif lease.step == "investigate":
            self.investigate(lease)
        else:
            previous = self.queue.previous(lease, "investigate")
            inputs, _ = self.queue.inputs(lease)
            report = build_report(
                self.queue.comparison(lease), [Finding.model_validate(item) for item in previous["findings"]],
                [Evidence.model_validate(item) for item in previous["evidence"]],
                fallback_reason=previous.get("fallback_reason"), investigation=previous.get("stats"),
                inputs=inputs, focus=previous.get("summary_focus"),
                registry=Registry.model_validate(lease.snapshot["registry"]),
                paper_baselines=lease.snapshot.get("workspace", {}).get("paper_baselines", []),
                research_diagnosis=previous.get("research_diagnosis"),
            )
            self.queue.publish(lease, report.model_dump(mode="json"))

    def investigate(self, lease: Lease):
        comparison = self.queue.comparison(lease)
        profile = lease.snapshot["profile"]
        result = Investigation()
        if lease.snapshot.get("research"):
            from .research_agent import run_diagnosis

            inputs, _ = self.queue.inputs(lease)
            diagnosis, stats = run_diagnosis(
                self.repo, comparison, inputs, self.queue.predictions(lease), lease.snapshot,
                lambda kind: self.queue.reserve(lease, kind, MAX_CALLS), project_id=inputs[0].project_id,
                preferences=lease.snapshot["research"].get("preferences", []),
            )
            diagnosis["preference_owner"] = lease.snapshot["research"].get("preference_owner")
            self.queue.checkpoint(lease, result.payload() | {
                "research_diagnosis": diagnosis, "stats": stats,
                "trace": [{"operation": item} for item in diagnosis["trace"]],
            }, "publish")
            return
        if profile["provider"] != "off" and comparison.investigation_needed():
            (baseline, candidate), _ = self.queue.inputs(lease)
            box = Toolbox(comparison, baseline, candidate)
            if profile["provider"] == "fake":
                provider = FakeProvider(profile["model"])
            elif os.environ.get("RUNREVIEW_MODEL_API_KEY") and profile["endpoint"] == self.repo.settings.model_base_url:
                provider = OpenAIProvider(profile["model"], profile["endpoint"], self.repo.settings.model_timeout)
            else:
                result.fallback_reason = "model_credentials_unavailable"
                self.queue.checkpoint(lease, result.payload(), "publish")
                return
            result = investigate(box, provider, lambda kind: self.queue.reserve(lease, kind, MAX_CALLS))
        self.queue.checkpoint(lease, result.payload(), "publish", result.evidence)

    def run_one(self, after_compare=None) -> bool:
        lease = self.queue.claim(self.owner)
        if lease is None:
            return False
        try:
            with self.heartbeat(lease):
                while True:
                    step = lease.step
                    self.advance(lease)
                    if step == "compare" and after_compare:
                        after_compare()
                    if step == "publish":
                        break
        except LostLease:
            log.info("Stale lease rejected for review %s, generation %s", lease.review_id, lease.generation)
        except OperationalError:
            log.warning("Database step interrupted for review %s", lease.review_id)
            try:
                self.queue.retry_or_fail(lease, "database_unavailable", retryable=True)
            except (OperationalError, LostLease):
                pass
        except Exception:
            log.exception("Review step failed for %s", lease.review_id)
            try:
                self.queue.retry_or_fail(lease, "worker_step_failed", retryable=False)
            except (OperationalError, LostLease):
                pass
        return True


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--pause-after-compare", action="store_true", help="Hold a checkpoint for the recovery demonstration.")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    repo = Repository(Settings.from_env())
    worker = Worker(repo)

    def hold():
        log.info("Comparison checkpoint committed; waiting for recovery demo to stop this process")
        Event().wait()

    while True:
        try:
            repo.scan_due()
            active = worker.run_one(after_compare=hold if args.pause_after_compare else None)
        except OperationalError:
            log.warning("Database is temporarily unavailable")
            active = False
        if args.once:
            return
        if not active:
            sleep(1)


if __name__ == "__main__":
    main()
