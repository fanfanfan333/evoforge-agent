"""R5 checks the actual miner admission rule against a scrubbed disposable experience."""

from typing import Any

from forgeflow.experience.models import ExperienceRecord
from forgeflow.privacy.scrubber import miner_eligible, scrub_experience_record


def INTERLOCK_PROBE() -> dict[str, Any]:
    marker = "example-verify@example.com"
    record = ExperienceRecord(
        tenant_id="self-test",
        summary=marker,
        reusable_steps=[{"note": marker}],
        decisions=[{"note": marker}],
    )
    denied = not miner_eligible(record)
    scrub_experience_record(record)
    ok = denied and miner_eligible(record) and marker not in str(record.to_dict())
    return {
        "ok": ok,
        "evidence": "未清洗经验被拒绝，摘要、步骤与决策已脱敏" if ok else "无证据：脱敏自检失败",
    }
