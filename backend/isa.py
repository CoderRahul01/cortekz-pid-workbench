"""Tag rules shared by extraction, audit and QA. Based on ISA-5.1 letters, not on any one plant."""
import re

VARIABLES = {
    "A": "Analysis", "B": "Burner / Flame", "C": "Conductivity", "D": "Density", "E": "Voltage", "F": "Flow",
    "G": "Gauging", "H": "Hand", "I": "Current", "J": "Power", "K": "Time", "L": "Level", "M": "Moisture",
    "P": "Pressure", "Q": "Quantity", "R": "Radiation", "S": "Speed", "T": "Temperature", "V": "Vibration",
    "W": "Weight", "X": "Unclassified", "Y": "Event", "Z": "Position",
}
FUNCTIONS = {
    "A": "Alarm", "C": "Controller", "E": "Element", "G": "Gauge", "I": "Indicator", "R": "Recorder",
    "S": "Switch", "T": "Transmitter", "Y": "Relay / Compute", "Q": "Totalizer", "W": "Well", "K": "Station",
}
VALVE_TYPES = {
    "PSV": "PSV", "PRV": "PSV", "TSV": "PSV", "SDV": "SDV", "ESDV": "SDV", "XV": "SDV", "BDV": "Blowdown",
    "MOV": "Motor operated", "HV": "Manual", "CV": "Control", "NRV": "Check", "PCV": "Control", "LCV": "Control",
    "FCV": "Control", "TCV": "Control", "PV": "Control", "LV": "Control", "FV": "Control", "TV": "Control",
}
# An area or unit number may come first, as in 20-LT-0101.
TAG = re.compile(r"(?:\d{2,4}[- ])?([A-Z]{1,5})[- ]?(\d{2,6}[A-Z]{0,2}(?:[/-][A-Z0-9]{1,3})?)")
LINE = re.compile(r"[\w/.\"”″]+(?:-[\w/.\"”″]+){2,}")


def normalize(tag: str) -> str:
    """Compare tags ignoring case, spacing, hyphens and quote style."""
    return re.sub(r"[^A-Z0-9/]", "", tag.upper())


def classify(text: str) -> str | None:
    """What a label looks like, judged by its shape alone."""
    text = text.strip().upper()
    if m := TAG.fullmatch(text):
        letters = m[1]
        if letters in VALVE_TYPES:
            return "valve"
        if letters == "I" or (letters[0] in VARIABLES and len(letters) > 1 and all(c in "ACEGIRSTYQWKHLD" for c in letters[1:])):
            return "instrument"
        return None
    if LINE.fullmatch(text) and sum(any(c.isdigit() for c in p) for p in text.split("-")) >= 2 and (
            '"' in text or text.count("-") >= 3):
        return "line"
    return None


def describe(tag: str) -> dict[str, str]:
    """Variable, function and loop from an instrument tag's letters."""
    m = TAG.fullmatch(tag.strip().upper())
    if not m:
        return {}
    letters, number = m[1], m[2]
    if letters == "I":
        return {"measured_variable": "", "function": "Interlock", "loop_id": number}
    words = [FUNCTIONS[c] for c in letters[1:] if c in FUNCTIONS]
    level = re.search(r"(HH|LL|H|L)$", letters[1:])
    if level:
        words.append({"HH": "High High", "LL": "Low Low", "H": "High", "L": "Low"}[level[1]])
    return {"measured_variable": VARIABLES.get(letters[0], ""), "function": " ".join(words), "loop_id": number}


def valve_type(tag: str) -> str:
    m = TAG.fullmatch(tag.strip().upper())
    return VALVE_TYPES.get(m[1], "") if m else ""
