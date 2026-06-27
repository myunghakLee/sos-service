import json
from typing import Any, Dict, List

from app import prompts
from app.llm import get_client


def analyze(case_record: Dict[str, Any], legal: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Connect retrieved legal excerpts to the current case for user-facing guidance."""
    if not legal:
        return {}
    llm = get_client()
    legal_view = [
        {
            "title": item.get("title"),
            "text": str(item.get("text") or "")[:700],
            "source_name": item.get("source_name"),
            "source_url": item.get("source_url"),
            "legal_basis": item.get("legal_basis"),
        }
        for item in legal[:5]
    ]
    try:
        out = llm.chat_json(
            [
                {"role": "system", "content": prompts.SYSTEM_PERSONA},
                {
                    "role": "user",
                    "content": prompts.LEGAL_ANALYSIS_INSTRUCTION.format(
                        case_json=json.dumps(case_record, ensure_ascii=False),
                        legal_json=json.dumps(legal_view, ensure_ascii=False),
                    ),
                },
            ],
            enable_thinking=False,
            max_tokens=1100,
            retries=1,
        )
    except Exception:  # noqa: BLE001
        return {}
    return out if isinstance(out, dict) else {}
