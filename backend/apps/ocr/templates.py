from dataclasses import dataclass


@dataclass(frozen=True)
class SheetTemplate:
    name: str
    display_name: str
    options_per_question: int
    columns: int
    option_letters: tuple[str, ...]
    mode: str = "OMR"  # OMR | TEXT_LIST


TEMPLATES: dict[str, SheetTemplate] = {
    "AUTO": SheetTemplate(
        name="AUTO",
        display_name="Auto-Detect Template",
        options_per_question=4,
        columns=1,
        option_letters=("A", "B", "C", "D"),
        mode="OMR",
    ),
    "SINGLE_COL_OMR_4": SheetTemplate(
        name="SINGLE_COL_OMR_4",
        display_name="Single-Column 4-Option OMR (A-D)",
        options_per_question=4,
        columns=1,
        option_letters=("A", "B", "C", "D"),
        mode="OMR",
    ),
    "TWO_COL_OMR_4": SheetTemplate(
        name="TWO_COL_OMR_4",
        display_name="Two-Column 4-Option OMR (A-D)",
        options_per_question=4,
        columns=2,
        option_letters=("A", "B", "C", "D"),
        mode="OMR",
    ),
    "FIVE_OPT_OMR": SheetTemplate(
        name="FIVE_OPT_OMR",
        display_name="Single-Column 5-Option OMR (A-E)",
        options_per_question=5,
        columns=1,
        option_letters=("A", "B", "C", "D", "E"),
        mode="OMR",
    ),
    "TAM_3COL_90": SheetTemplate(
        name="TAM_3COL_90",
        display_name="Tamaulipas 3-Column 90-Question OMR (A-D)",
        options_per_question=4,
        columns=3,
        option_letters=("A", "B", "C", "D"),
        mode="OMR",
    ),
    "TAM_3COL_100": SheetTemplate(
        name="TAM_3COL_100",
        display_name="Tamaulipas 3-Column 100-Question OMR (A-D)",
        options_per_question=4,
        columns=3,
        option_letters=("A", "B", "C", "D"),
        mode="OMR",
    ),
    "HANDWRITTEN_LIST": SheetTemplate(
        name="HANDWRITTEN_LIST",
        display_name="Handwritten / Printed List (1 - A)",
        options_per_question=5,
        columns=1,
        option_letters=("A", "B", "C", "D", "E"),
        mode="TEXT_LIST",
    ),
}


def get_template(template_name: str | None) -> SheetTemplate:
    key = (template_name or "AUTO").strip().upper()
    return TEMPLATES.get(key, TEMPLATES["AUTO"])


def list_template_choices() -> list[dict]:
    return [
        {
            "name": t.name,
            "display_name": t.display_name,
            "options_per_question": t.options_per_question,
            "columns": t.columns,
            "mode": t.mode,
        }
        for t in TEMPLATES.values()
    ]
