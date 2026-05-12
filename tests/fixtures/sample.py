"""Sample Python file used as test fixture."""
from util.db import fetch_user
import os


def parse_person(raw: dict) -> "Person":
    data = fetch_user(raw["id"])
    return Person(data)


class Person:
    """A person entity."""

    def __init__(self, data: dict) -> None:
        self.data = data

    def get_data(self) -> dict:
        result = fetch_user(self.data["id"])
        return result

    def _validate(self) -> bool:
        check = os.path.exists(self.data.get("path", ""))
        return check
