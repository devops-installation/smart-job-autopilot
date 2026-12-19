from typing import Type
from adapters.base_adapter import BasePlatformAdapter
from adapters.generic_adapter import GenericAdapter
from adapters.greenhouse_adapter import GreenhouseAdapter
from adapters.hireease_adapter import HireEaseAdapter
from adapters.hirist_adapter import HiristAdapter
from adapters.indeed_adapter import IndeedAdapter
from adapters.instahire_adapter import InstaHireAdapter
from adapters.lever_adapter import LeverAdapter
from adapters.linkedin_adapter import LinkedInAdapter
from adapters.naukri_adapter import NaukriAdapter
from adapters.workday_adapter import WorkdayAdapter

ADAPTER_CLASSES: list[Type[BasePlatformAdapter]] = [
    NaukriAdapter,
    WorkdayAdapter,
    LinkedInAdapter,
    IndeedAdapter,
    HiristAdapter,
    HireEaseAdapter,
    InstaHireAdapter,
    GreenhouseAdapter,
    LeverAdapter,
    GenericAdapter,
]


def detect_best_adapter(url: str = "", title: str = "", dom_html: str = "") -> BasePlatformAdapter:
    """Dynamically pick the highest-scoring platform adapter, falling back to GenericAdapter."""
    best_cls: Type[BasePlatformAdapter] = GenericAdapter
    best_score = -1.0
    for cls in ADAPTER_CLASSES:
        score = cls.detect_platform(url=url, title=title, dom_html=dom_html)
        if score > best_score:
            best_score = score
            best_cls = cls
    return best_cls()
