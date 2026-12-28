"""A scripted `Researcher` for tests and demos. It never touches the network."""

from __future__ import annotations

from vitalis.search.adapter import ResearchReport

__all__ = ["FakeResearcher"]

_EMPTY = ResearchReport("no_reliable_sources", ())


class FakeResearcher:
    """Returns the given reports in order (the last one repeats), or raises `error`. Records every query."""

    def __init__(self, *reports: ResearchReport, error: Exception | None = None) -> None:
        self._reports = list(reports)
        self._error = error
        self.queries: list[str] = []
        self.health_flags: list[bool] = []

    def research(self, query: str, *, health: bool = True) -> ResearchReport:
        self.queries.append(query)
        self.health_flags.append(health)
        if self._error is not None:
            raise self._error
        if not self._reports:
            return _EMPTY
        return self._reports.pop(0) if len(self._reports) > 1 else self._reports[0]
