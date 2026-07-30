from pathlib import Path


REPO = Path(__file__).resolve().parents[1]


def test_missing_research_search_control_is_guarded_before_use():
    index = (REPO / "static" / "index.html").read_text(encoding="utf-8")
    settings = (REPO / "static" / "js" / "settings.js").read_text(encoding="utf-8")
    start = settings.index("async function initResearchSearchSettings()")
    end = settings.index("/* ── Agent Settings", start)
    initializer = settings[start:end]

    assert 'id="set-researchSearch"' not in index
    guard = "if (!searchSel || searchSel.dataset.settingsBound === 'true') return;"
    assert guard in initializer
    assert initializer.index(guard) < initializer.index("searchSel.querySelectorAll")
    assert initializer.index(guard) < initializer.index("searchSel.addEventListener")
    assert "searchSel.dataset.settingsBound = 'true';" in initializer
