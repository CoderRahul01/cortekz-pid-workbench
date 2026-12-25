"""Answers questions about a sheet from its extracted rows, and checks its own citations."""
import json
import re
from pathlib import Path
from typing import Any

from backend import prompts
from backend.ai_gateway import Gateway
from backend.config import FAST_MODEL
from backend.extraction_pipeline import crop, image_block
from backend.isa import normalize

MAX_TOOL_TURNS = 4
RELATIONS = ("connected_to", "from_location", "to_location", "associated_line", "actuator_accessories", "equipment_tag", "loop_id")


def _tool(name: str, description: str, **properties: Any) -> dict[str, Any]:
    return {"name": name, "description": description,
            "input_schema": {"type": "object", "properties": properties, "required": [], "additionalProperties": False}}


TOOLS = [
    _tool("search_engineering_items", "Find rows in the instrument, line, valve, equipment and nozzle lists. All filters are optional; "
          "`text` matches tags and every attribute. Returns `total` and up to 60 rows.",
          text={"type": "string"}, category={"type": "string", "enum": ["instrument", "line", "valve", "equipment", "nozzle"]}),
    _tool("get_sheet_summary_and_nozzles", "Sheet title, summary, tag conventions, counts per list, equipment data and the nozzle schedule."),
    _tool("get_qa_findings", "Problems found on the drawing: missing set pressures, unresolved values, unmatched nozzles, duplicates."),
    _tool("trace_connections", "Items directly related to one tag: same loop, same line, or named in its connections.", tag={"type": "string"}),
    _tool("inspect_drawing_region", "Look at the drawing around one tag. Use when the rows do not settle the question.", tag={"type": "string"}),
]


class ChatAgent:
    def __init__(self, gateway: Gateway, sheet: dict[str, Any], items: list[dict[str, Any]], findings: list[dict[str, Any]], folder: Path):
        self.gateway, self.sheet, self.findings, self.folder = gateway, sheet, findings, folder
        self.items = [i for i in items if i["review_status"] != "rejected"]
        self.by_tag = {normalize(i["tag"]): i for i in self.items}
        self.totals: set[int] = set()

    async def ask(self, question: str, history: list[dict[str, str]]) -> dict[str, Any]:
        messages: list[dict[str, Any]] = [*history, {"role": "user", "content": question}]
        used, corrected, turns = [], False, 0
        while True:
            out_of_turns = turns >= MAX_TOOL_TURNS
            reply = await self.gateway.call(
                purpose="chat", sheet_id=self.sheet["id"], model=FAST_MODEL, max_tokens=8000, system=prompts.CHAT, tools=TOOLS,
                tool_choice={"type": "none"} if out_of_turns else {"type": "auto"}, output_config={"effort": "medium"}, messages=messages)
            messages.append({"role": "assistant", "content": reply.content})
            calls = [b for b in reply.content if b["type"] == "tool_use"]
            if reply.stop_reason == "tool_use" and calls:
                turns += 1
                results = []
                for c in calls:
                    used.append(c["name"])
                    results.append({"type": "tool_result", "tool_use_id": c["id"], "content": self._run(c["name"], c["input"])})
                messages.append({"role": "user", "content": results})
                continue
            if reply.stop_reason != "end_turn" or not reply.text:
                return {"answer": "I couldn't complete an answer to that. Try a narrower question.", "tags": [], "verified": False, "tools": used}
            problems = self.check(reply.text)
            if problems and not corrected:
                corrected = True
                messages.append({"role": "user", "content": "Your answer breaks the citation rules: " + "; ".join(problems) + ". Reply with a corrected answer only."})
                continue
            tags = list(dict.fromkeys(re.findall(r"\[\[(.+?)\]\]", reply.text)))
            return {"answer": re.sub(r"<<\s*(\d+)\s*>>", r"\1", reply.text), "tags": [t for t in tags if normalize(t) in self.by_tag],
                    "verified": not problems, "tools": used}

    def check(self, answer: str) -> list[str]:
        """Every cited tag must exist, and every count must come from a tool or equal the tags cited."""
        cited = {normalize(t) for t in re.findall(r"\[\[(.+?)\]\]", answer)}
        problems = [f"{t} is not on this sheet" for t in sorted(cited - self.by_tag.keys())]
        allowed = self.totals | {len(cited)}
        return problems + [f"count {n} was not returned by a tool" for n in re.findall(r"<<\s*(\d+)\s*>>", answer) if int(n) not in allowed]

    def _run(self, name: str, args: dict[str, Any]) -> Any:
        if name == "inspect_drawing_region":
            item = self.by_tag.get(normalize(args.get("tag", "")))
            if not item or not item["locations"]:
                return "No position is known for that tag."
            return [image_block(crop(self.folder, item["locations"][0], context=3))]
        handler = {"search_engineering_items": self._search, "get_sheet_summary_and_nozzles": self._summary,
                   "get_qa_findings": self._qa, "trace_connections": self._trace}.get(name)
        return json.dumps(handler(args)) if handler else "Unknown tool."

    def _rows(self, items: list[dict[str, Any]]) -> dict[str, Any]:
        self.totals.add(len(items))
        rows = [{"tag": i["tag"], "category": i["category"], "confidence": i["confidence"], "review": i["review_status"],
                 **{k: v for k, v in i["data"].items() if v and k != "visual_evidence"}} for i in items[:60]]
        return {"total": len(items), "rows": rows}

    def _search(self, args: dict[str, Any]) -> dict[str, Any]:
        words = args.get("text", "").lower().split()

        def hit(i: dict[str, Any]) -> bool:
            hay = f"{i['tag']} {i['category']} {' '.join(map(str, i['data'].values()))}".lower()
            return all(w in hay or (normalize(w) and normalize(w) in normalize(i["tag"])) for w in words)

        return self._rows([i for i in self.items if args.get("category") in (None, "", i["category"]) and hit(i)])

    def _summary(self, _: dict[str, Any]) -> dict[str, Any]:
        counts = {c: sum(i["category"] == c for i in self.items) for c in ("instrument", "line", "valve", "equipment", "nozzle")}
        rows = self._rows([i for i in self.items if i["category"] in ("equipment", "nozzle")])
        self.totals.update(counts.values())
        return {**self.sheet["plan"], "totals": counts, "warnings": self.sheet["warnings"], "equipment_and_nozzles": rows["rows"]}

    def _qa(self, _: dict[str, Any]) -> dict[str, Any]:
        self.totals.add(len(self.findings))
        return {"total": len(self.findings), "findings": [{k: f[k] for k in ("severity", "title", "detail", "tags")} for f in self.findings]}

    def _trace(self, args: dict[str, Any]) -> dict[str, Any]:
        start = self.by_tag.get(normalize(args.get("tag", "")))
        if not start:
            return {"error": "That tag is not on this sheet."}

        def mentions(a: dict, b: dict) -> bool:
            text = normalize(" ".join(str(a["data"].get(k, "")) for k in RELATIONS))
            return len(normalize(b["tag"])) > 3 and normalize(b["tag"]) in text

        loop = start["data"].get("loop_id")
        related = [i for i in self.items if i is not start and (
            mentions(start, i) or mentions(i, start) or (loop and loop == i["data"].get("loop_id")))]
        return {"item": self._rows([start])["rows"][0], "related": self._rows(related)}
