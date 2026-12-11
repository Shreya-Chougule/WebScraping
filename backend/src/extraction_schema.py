import csv
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Optional


@dataclass
class ExtractedProject:
    title: str
    description: Optional[str]
    budget: Optional[str]
    currency: Optional[str]
    posted_date: Optional[str]
    deadline: Optional[str]
    technologies: list[str]
    project_type: Optional[str]
    source_name: str
    original_url: Optional[str]
    pricing_type: Optional[str] = None
    client_name: Optional[str] = None
    location: Optional[str] = None
    contact_info: Optional[str] = None
    category: Optional[str] = None
    confidence_score: Optional[float] = None
    is_relevant: bool = True
    availability: Optional[str] = None

    def to_dict(self) -> dict:
        """Convert the project into a dictionary for export."""
        return asdict(self)


def save_projects_json(
    projects: list[ExtractedProject],
    output_path: str,
) -> None:
    """Save extracted projects as a JSON array."""
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    data = [project.to_dict() for project in projects]

    with path.open("w", encoding="utf-8") as file:
        json.dump(data, file, indent=2, ensure_ascii=False)


def save_projects_csv(
    projects: list[ExtractedProject],
    output_path: str,
) -> None:
    """Save extracted projects as a CSV file."""
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    fieldnames = list(ExtractedProject.__dataclass_fields__.keys())

    with path.open(
        "w",
        newline="",
        encoding="utf-8-sig",
    ) as file:
        writer = csv.DictWriter(file, fieldnames=fieldnames)
        writer.writeheader()

        for project in projects:
            row = project.to_dict()
            row["technologies"] = ", ".join(row["technologies"])
            # Protect against CSV formula injection
            sanitized_row = {}
            for k, v in row.items():
                if isinstance(v, str) and v and v[0] in ("=", "+", "-", "@", "\t", "\r"):
                    sanitized_row[k] = f"'{v}"
                else:
                    sanitized_row[k] = v
            writer.writerow(sanitized_row)
