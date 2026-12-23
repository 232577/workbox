"""Pixel positions for grouped active rows, independent of Qt widget lifetime."""

from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from itertools import chain


BATCH_INSET = 5
ROW_GAP = 4
BATCH_GAP = 5


@dataclass(frozen=True)
class ActiveLaneAnchor:
    batch: object
    project: int
    offset: int


class ActiveLaneGeometry:
    def __init__(self, groups):
        self.ids, self.tops, self.bottoms, self.row_batches = [], [], [], []
        self.by_id, self.batches = {}, {}
        self.batch_ids, self.batch_tops, self.batch_bottoms = [], [], []
        y = 0
        for batch, heading_height, rows in groups:
            top = y
            y += BATCH_INSET + heading_height + ROW_GAP
            for pid, height in rows:
                if pid in self.by_id or height <= 0:
                    raise ValueError('invalid active project geometry')
                self.by_id[pid] = len(self.ids)
                self.ids.append(pid)
                self.row_batches.append(batch)
                self.tops.append(y)
                self.bottoms.append(y + height)
                y += height + ROW_GAP
            y += BATCH_INSET - ROW_GAP
            self.batches[batch] = (top, y, heading_height)
            self.batch_ids.append(batch)
            self.batch_tops.append(top)
            self.batch_bottoms.append(y)
            y += BATCH_GAP
        self.height = y - BATCH_GAP + 1 if self.ids else 0

    def anchor(self, scroll):
        if not self.ids or not scroll:
            return None
        row = min(bisect_right(self.bottoms, scroll), len(self.ids) - 1)
        return ActiveLaneAnchor(self.row_batches[row], self.ids[row], scroll - self.tops[row])

    def scroll_to_anchor(self, anchor, viewport, *, previous=None, fallback=0):
        maximum = max(0, self.height - viewport)
        if anchor is None:
            return min(maximum, max(0, fallback))
        row = self.by_id.get(anchor.project)
        if row is not None and self.row_batches[row] != anchor.batch and previous is not None:
            row = None
        offset = anchor.offset
        if row is None and previous is not None and anchor.project in previous.by_id:
            former = previous.by_id[anchor.project]
            order = chain(range(former + 1, len(previous.ids)), range(former - 1, -1, -1))
            nearest = None
            for i in order:
                other = self.by_id.get(previous.ids[i])
                if other is None:
                    continue
                if nearest is None:
                    nearest = other
                if self.row_batches[other] == anchor.batch:
                    row = other
                    break
            if row is None:
                row = nearest
            offset = max(0, offset)
        if row is None:
            return min(maximum, max(0, fallback))
        # If the anchor is the first card, a partially visible batch header
        # can have a larger negative offset than the normal inter-row gap.
        top = self.tops[row]
        minimum = (self.bottoms[row - 1] if row else 0) - top
        value = top + max(minimum, min(self.bottoms[row] - top - 1, offset))
        return min(maximum, max(0, value))

    def visible(self, scroll, viewport, *, overscan=96):
        start, stop = max(0, scroll - overscan), scroll + max(1, viewport) + overscan
        a = bisect_right(self.bottoms, start)
        b = bisect_left(self.tops, stop)
        first_batch = bisect_right(self.batch_bottoms, start)
        last_batch = bisect_left(self.batch_tops, stop)
        return self.ids[a:b], self.batch_ids[first_batch:last_batch]
