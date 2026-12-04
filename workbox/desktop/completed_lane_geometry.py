"""Pixel geometry for a windowed completed-project lane (no application state)."""
from bisect import bisect_left, bisect_right
from dataclasses import dataclass


@dataclass(frozen=True)
class ReadingAnchor:
    project_id: int
    offset: int


class CompletedLaneGeometry:
    """Keep stable project positions independent of the widgets currently painted."""

    def __init__(self, rows, *, spacing=5, padding=0):
        if spacing < 0 or padding < 0:
            raise ValueError("invalid lane spacing")
        self.spacing = spacing
        self.ids = []
        self.tops = []
        self.bottoms = []
        self.by_id = {}
        position = padding
        for pid, height in rows:
            if height <= 0 or pid in self.by_id:
                raise ValueError("invalid completed project geometry")
            self.by_id[pid] = len(self.ids)
            self.ids.append(pid)
            self.tops.append(position)
            self.bottoms.append(position + height)
            position += height + spacing
        self.height = position - spacing + padding if self.ids else 2 * padding

    def anchor(self, scroll):
        if not self.ids:
            return None
        row = min(len(self.ids) - 1, bisect_right(self.bottoms, scroll))
        return ReadingAnchor(self.ids[row], scroll - self.tops[row])

    def scroll_to_anchor(self, anchor, viewport, *, previous=None, fallback=0):
        maximum = max(0, self.height - viewport)
        if anchor is None:
            return min(maximum, max(0, fallback))
        row = self.by_id.get(anchor.project_id)
        offset = anchor.offset
        if row is None and previous is not None and anchor.project_id in previous.by_id:
            former = previous.by_id[anchor.project_id]
            following = (previous.ids[i] for i in range(former + 1, len(previous.ids)))
            preceding = (previous.ids[i] for i in range(former - 1, -1, -1))
            for candidates in (following, preceding):
                replacement = next((pid for pid in candidates if pid in self.by_id), None)
                if replacement is not None:
                    row, offset = self.by_id[replacement], 0
                    break
        if row is None:
            return min(maximum, max(0, fallback))
        height = self.bottoms[row] - self.tops[row]
        value = self.tops[row] + max(-self.spacing, min(height - 1, offset))
        return min(maximum, max(0, value))

    def visible_rows(self, scroll, viewport, *, overscan=96):
        if viewport <= 0 or not self.ids:
            return ()
        overscan = max(0, overscan)
        start = bisect_right(self.bottoms, max(0, scroll - overscan))
        stop = bisect_left(self.tops, scroll + viewport + overscan)
        return tuple((self.ids[row], self.tops[row], self.bottoms[row] - self.tops[row])
                     for row in range(start, stop))
