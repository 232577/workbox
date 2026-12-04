from workbox.desktop.completed_lane_geometry import CompletedLaneGeometry, ReadingAnchor


def test_large_completed_lane_only_materializes_viewport_and_buffer():
    rows = [(project_id, 34 + (project_id % 3) * 16) for project_id in range(1, 877)]
    geom = CompletedLaneGeometry(rows, spacing=5)
    anchor = ReadingAnchor(460, 12)
    pos = geom.scroll_to_anchor(anchor, 420)
    visible = geom.visible_rows(pos, 420)
    assert geom.anchor(pos) == anchor
    assert len(visible) < 18
    assert len(geom.ids) == 876
    assert 460 in {item[0] for item in visible}
    assert geom.height == sum(h for _, h in rows) + 875 * 5


def test_larger_fonts_keep_reading_row_when_height_above_changes():
    initial = CompletedLaneGeometry([(x, 34) for x in range(1, 100)])
    chosen = ReadingAnchor(44, 11)
    after = CompletedLaneGeometry([(x, 66 if x % 2 else 41) for x in range(1, 100)])
    assert initial.anchor(initial.scroll_to_anchor(chosen, 350)) == chosen
    assert after.anchor(after.scroll_to_anchor(chosen, 350, previous=initial)) == chosen
    assert after.scroll_to_anchor(chosen, 350) > initial.scroll_to_anchor(chosen, 350)


def test_removal_keeps_next_surviving_project_and_clamps_scroll():
    before = CompletedLaneGeometry([(i, 38) for i in range(50)])
    after = CompletedLaneGeometry([(i, 38) for i in range(50) if i not in (14, 15)])
    assert after.anchor(after.scroll_to_anchor(ReadingAnchor(14, 7), 225, previous=before)) == ReadingAnchor(16, 0)
    assert after.scroll_to_anchor(ReadingAnchor(49, 300), 600) == after.height - 600
    assert CompletedLaneGeometry([]).scroll_to_anchor(ReadingAnchor(0, 0), 600, fallback=123) == 0


def test_exact_pixel_intersection_and_gap_anchor():
    g = CompletedLaneGeometry([(1, 20), (2, 30)], spacing=5, padding=2)
    assert g.visible_rows(3, 18, overscan=0) == ((1, 2, 20),)
    assert g.visible_rows(22, 5, overscan=0) == ()
    assert g.visible_rows(27, 2, overscan=0) == ((2, 27, 30),)
    assert g.anchor(23) == ReadingAnchor(2, -4)
    assert g.scroll_to_anchor(g.anchor(23), 10) == 23
