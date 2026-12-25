"""Shapes Claude must return. Every field is required; "" means not shown on the drawing."""
from typing import Literal

from pydantic import BaseModel, Field

Category = Literal["instrument", "line", "valve", "equipment", "nozzle"]


class Grounded(BaseModel):
    anchor_ids: list[str] = Field(description="IDs of the listed text anchors that spell this item's tag, or label it")


class Nozzle(Grounded):
    tag: str
    size: str
    service: str
    equipment_tag: str


class Equipment(Grounded):
    tag: str
    name: str
    equipment_type: str
    design_pressure: str
    design_temp: str
    operating_conditions: str
    material: str
    notes: str


class SheetPlan(BaseModel):
    title: str
    drawing_number: str
    revision: str
    summary: str = Field(description="Two or three sentences on what this sheet shows")
    tag_conventions: str = Field(description="How instrument, valve, line and equipment tags are built on this sheet")
    legend_notes: str = Field(description="Symbol or abbreviation meanings stated on the sheet")
    equipment: list[Equipment]
    nozzles: list[Nozzle]


class Drawn(Grounded):
    symbol_box: list[int] = Field(description="[x0, y0, x1, y1] of the symbol in pixels of the tile image")


class Instrument(Drawn):
    tag: str
    loop_id: str
    measured_variable: str
    function: str
    mounting_location: Literal["Field", "DCS / Control Room", "SIS / Safety", "Local Panel", "Unknown"]
    connected_to: str
    fail_action: str
    notes: str
    visual_evidence: str


class Line(Drawn):
    tag: str
    size: str
    fluid_service: str
    unit: str
    pipe_spec: str
    from_location: str
    to_location: str
    notes: str


class Valve(Drawn):
    tag: str
    valve_type: str
    size: str
    fail_position: Literal["FC", "FO", "FL", "Unknown", "N/A"]
    special_requirements: str
    associated_line: str
    actuator_accessories: str
    notes: str


class TileExtraction(BaseModel):
    instruments: list[Instrument]
    lines: list[Line]
    valves: list[Valve]
    equipment: list[Equipment]


class Verdict(BaseModel):
    anchor_id: str
    category: Literal["instrument", "line", "valve", "equipment", "not_an_item"]
    tag: str = Field(description="The tag as you read it in the image")
    description: str
    reason: str


class Verdicts(BaseModel):
    verdicts: list[Verdict]
