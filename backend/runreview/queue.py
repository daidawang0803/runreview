from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import and_, func, or_, select
from sqlalchemy.dialects.postgresql import insert

from .comparison import ComparisonResult
from .contracts import Run, SplitFingerprint
from .repository import Repository, add_event
from .schema import artifacts, evidence, reports, reviews, runs, steps


class LostLease(Exception):
    pass


@dataclass
class Lease:
    review_id: str
    owner: str
    generation: int
    step: str
    snapshot: dict


class Queue:
    def __init__(self, repository: Repository):
        self.engine = repository.engine
        self.ttl = timedelta(seconds=repository.settings.lease_seconds)

    def claim(self, owner: str) -> Lease | None:
        with self.engine.begin() as conn:
            row = conn.execute(select(reviews).where(or_(
                and_(reviews.c.status.in_(["queued", "retry_wait"]), reviews.c.next_run_at <= func.now()),
                and_(reviews.c.status == "running", reviews.c.lease_until <= func.now()),
            )).order_by(reviews.c.next_run_at, reviews.c.id).limit(1)
                .with_for_update(skip_locked=True)).mappings().one_or_none()
            if row is None:
                return None
            generation = row["lease_generation"] + 1
            conn.execute(reviews.update().where(reviews.c.id == row["id"]).values(
                status="running", lease_owner=owner, lease_until=func.clock_timestamp() + self.ttl,
                lease_generation=generation,
            ))
            kind = "lease_reclaimed" if row["status"] == "running" else "claimed"
            add_event(conn, row["id"], kind, step=row["step"], generation=generation)
            return Lease(row["id"], owner, generation, row["step"], row["snapshot"])

    @staticmethod
    def _fenced(conn, lease: Lease, *, check_step: bool = True):
        row = conn.execute(select(reviews).where(reviews.c.id == lease.review_id)
                           .with_for_update()).mappings().one()
        if (
            row["status"] != "running" or row["lease_owner"] != lease.owner
            or row["lease_generation"] != lease.generation or (check_step and row["step"] != lease.step)
            or row["lease_until"] <= conn.scalar(select(func.clock_timestamp()))
        ):
            raise LostLease(lease.review_id)
        return row

    def renew(self, lease: Lease) -> None:
        with self.engine.begin() as conn:
            self._fenced(conn, lease, check_step=False)
            conn.execute(reviews.update().where(reviews.c.id == lease.review_id).values(
                lease_until=func.clock_timestamp() + self.ttl,
            ))

    def inputs(self, lease: Lease):
        with self.engine.connect() as conn:
            review = conn.execute(select(reviews.c.baseline_id, reviews.c.candidate_id).where(
                reviews.c.id == lease.review_id,
            )).one()
            by_id = {row.id: row for row in conn.execute(
                select(runs.c.id, runs.c.manifest, runs.c.verified_split)
                .where(runs.c.id.in_([review.baseline_id, review.candidate_id])),
            )}
        old, new = by_id[review.baseline_id], by_id[review.candidate_id]
        manifests = (Run.model_validate(old.manifest), Run.model_validate(new.manifest))
        fingerprints = tuple(
            SplitFingerprint.model_validate(row.verified_split) if row.verified_split else None for row in (old, new)
        )
        return manifests, fingerprints

    def previous(self, lease: Lease, step: str):
        with self.engine.connect() as conn:
            return conn.execute(select(steps.c.result).where(
                steps.c.review_id == lease.review_id, steps.c.step == step,
            )).scalar_one()

    def predictions(self, lease: Lease) -> tuple[bytes | None, bytes | None]:
        with self.engine.connect() as conn:
            pair = conn.execute(select(reviews.c.baseline_id, reviews.c.candidate_id).where(reviews.c.id == lease.review_id)).one()
            query = select(artifacts.c.run_id, artifacts.c.payload).where(artifacts.c.run_id.in_(list(pair)))
            payloads = {key: value for key, value in conn.execute(query)}
        return payloads.get(pair.baseline_id), payloads.get(pair.candidate_id)

    def comparison(self, lease: Lease) -> ComparisonResult:
        return ComparisonResult.model_validate(self.previous(lease, "compare"))

    def checkpoint(self, lease: Lease, result, next_step: str, facts=()) -> None:
        with self.engine.begin() as conn:
            self._fenced(conn, lease)
            conn.execute(insert(steps).values(
                review_id=lease.review_id, step=lease.step, generation=lease.generation, result=result,
            ))
            rows = [
                {"review_id": lease.review_id, "id": item.evidence_id, "step": lease.step, "fact": item.model_dump(mode="json")}
                for item in facts
            ]
            if rows:
                conn.execute(insert(evidence), rows)
            conn.execute(reviews.update().where(reviews.c.id == lease.review_id).values(step=next_step))
            add_event(conn, lease.review_id, "checkpoint_committed", step=lease.step, generation=lease.generation)
            if result.get("fallback_reason"):
                add_event(conn, lease.review_id, "rules_fallback", reason=result["fallback_reason"])
            if result.get("trace"):
                for entry in result["trace"]:
                    add_event(conn, lease.review_id, "investigation_trace", **entry)
        lease.step = next_step

    def reserve(self, lease: Lease, kind: str, limit: int) -> bool:
        column = {"model": "model_calls", "tool": "tool_calls"}[kind]
        with self.engine.begin() as conn:
            row = self._fenced(conn, lease)
            if row[column] >= limit:
                return False
            used = row[column] + 1
            conn.execute(reviews.update().where(reviews.c.id == lease.review_id).values(**{column: used}))
            return True

    def publish(self, lease: Lease, payload) -> None:
        with self.engine.begin() as conn:
            self._fenced(conn, lease)
            conn.execute(insert(steps).values(
                review_id=lease.review_id, step="publish", generation=lease.generation, result={"status": "published"},
            ))
            conn.execute(insert(reports).values(review_id=lease.review_id, payload=payload))
            conn.execute(reviews.update().where(reviews.c.id == lease.review_id).values(
                status="finished", lease_owner=None, lease_until=None, failure_code=None,
            ))
            add_event(conn, lease.review_id, "report_published", mode=payload["report_mode"])

    def retry_or_fail(self, lease: Lease, code: str, *, retryable: bool) -> None:
        with self.engine.begin() as conn:
            row = self._fenced(conn, lease)
            failures = row["failures"] + 1
            status = "retry_wait" if retryable and failures < 3 else "failed"
            conn.execute(reviews.update().where(reviews.c.id == lease.review_id).values(
                status=status, lease_owner=None, lease_until=None, failures=failures, failure_code=code,
                next_run_at=func.clock_timestamp() + timedelta(seconds=failures),
            ))
            add_event(conn, lease.review_id, status, code=code, step=lease.step, generation=lease.generation)
