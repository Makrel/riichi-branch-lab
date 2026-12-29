from __future__ import annotations

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "release"


class VisualTests(unittest.TestCase):
    def test_side_tiles_rotate_toward_edges(self):
        css = (ROOT / "web" / "styles.css").read_text(encoding="utf-8")
        self.assertIn(".seat-left .tile img { transform: translate(-50%, -50%) rotate(90deg); }", css)
        self.assertIn(".seat-right .tile img { transform: translate(-50%, -50%) rotate(-90deg); }", css)

    def test_last_draw_offsets_toward_center(self):
        css = (ROOT / "web" / "styles.css").read_text(encoding="utf-8")
        self.assertIn(".seat-bottom .hand .tile.last-draw { transform: translateY(-18%); }", css)
        self.assertIn(".seat-top .hand .tile.last-draw { transform: translateY(18%); }", css)
        self.assertIn(".seat-left .hand .tile.last-draw { transform: translateX(18%); }", css)
        self.assertIn(".seat-right .hand .tile.last-draw { transform: translateX(-18%); }", css)

    def test_tile_faces_are_images_without_captions(self):
        script = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
        self.assertIn('image.src = tileAsset(tile);', script)
        self.assertNotIn('el("span", "code", tile.key)', script)

    def test_tile_sets_support_regular_and_black_variants(self):
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        script = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
        self.assertIn('id="black-tiles"', html)
        self.assertIn('const variant = state.blackTiles ? "Black" : "Regular";', script)
        self.assertIn('return `/assets/tiles/${variant}/${name}.png`;', script)
        for variant in ("Regular", "Black"):
            for name in ("Man1.png", "Pin5-Dora.png", "Sou9.png", "Ton.png", "Chun.png"):
                self.assertTrue((ROOT / "web" / "assets" / "tiles" / variant / name).is_file())
        license_file = ROOT / "web" / "assets" / "tiles" / "FLUFFYSTUFF-LICENSE.md"
        self.assertIn("public domain", license_file.read_text(encoding="utf-8"))

    def test_evaluation_section_moved_under_the_table(self):
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        self.assertGreater(html.index('class="panel evaluation-panel"'), html.index('<div class="workspace">'))
        self.assertLess(html.index('class="panel evaluation-panel"'), html.index('class="panel timeline-panel"'))
        self.assertNotIn('<details id="evaluation-panel"', html)

    def test_discard_zones_clear_the_hands(self):
        css = (ROOT / "web" / "styles.css").read_text(encoding="utf-8")
        self.assertIn(".discard-left { left: calc(6% + 39px);", css)
        self.assertIn(".discard-right { right: calc(6% + 39px);", css)
        self.assertIn(".discard-top { left: 50%; top: 92px;", css)
        self.assertIn(".discard-bottom { left: 50%; bottom: 96px;", css)
        self.assertIn(".seat-bottom .seat-body { align-items: flex-end; justify-content: center; order: -1; }", css)
        self.assertIn(".seat-bottom .seat-header { margin-top: 6px; margin-bottom: 0; }", css)

    def test_side_discard_rows_go_toward_center(self):
        css = (ROOT / "web" / "styles.css").read_text(encoding="utf-8")
        self.assertIn(".discard-left .discards { direction: rtl; }", css)
        self.assertIn(".discard-right .discards { direction: ltr; }", css)
        self.assertIn(".discards .tile.riichi-discard", css)

    def test_branch_path_sits_under_copy_button(self):
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        actions = html.index('class="branch-actions"')
        copy = html.index('id="copy-branch"')
        path = html.index('id="branch-path"')
        self.assertLess(actions, copy)
        self.assertLess(copy, path)

    def test_branch_back_step_and_view_owner_marks(self):
        script = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
        self.assertIn("if (delta < 0 && state.path.length)", script)
        self.assertIn("state.path.pop()", script)
        self.assertIn("view-owner", script)
        self.assertIn("path-owner view", script)
        css = (ROOT / "web" / "styles.css").read_text(encoding="utf-8")
        self.assertIn(".path-owner.view", css)
        self.assertIn("width: 14px; height: 14px", css)

    def test_player_paths_section_sits_above_table_and_branches(self):
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        paths = html.index('class="panel player-paths-panel"')
        workspace = html.index('class="workspace"')
        table = html.index('class="panel table-panel"')
        branches = html.index('class="panel branch-panel"')
        evaluation = html.index('class="panel evaluation-panel"')
        self.assertLess(paths, workspace)
        self.assertLess(workspace, table)
        self.assertLess(workspace, branches)
        self.assertLess(workspace, evaluation)
        script = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
        self.assertIn("function renderPaths", script)
        self.assertIn("paths-playhead", script)
        self.assertIn("drawPathsOverlay", script)
        self.assertIn("gridTemplateColumns", script)
        self.assertIn("repeat(${total}, 24px)", script)
        self.assertIn("wallIndex % 4 !== lineIndex", script)

    def test_branches_use_school_and_state_badges_instead_of_scores(self):
        script = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
        self.assertIn("optionBadges", script)
        self.assertIn("MAX_SCHOOL_MARKS", script)
        self.assertIn("option-marks", script)
        self.assertIn("VERDICT_GLYPH", script)
        self.assertIn('el("span", `${kind}-glyph', script)
        self.assertNotIn('evaluation.scores.speed', script)
        self.assertNotIn('evaluation.scores.defense', script)

    def test_mortal_reference_toggle_and_badge_are_wired(self):
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        script = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
        css = (ROOT / "web" / "styles.css").read_text(encoding="utf-8")
        self.assertIn('id="use-mortal"', html)
        self.assertIn('id="reference-status"', html)
        self.assertIn('params.set("mortal", "1")', script)
        self.assertIn('"reference-badge"', script)
        self.assertIn(".reference-badge", css)
        self.assertIn("только фактический кадр", script)
        self.assertIn('id="use-mortal-live"', html)
        self.assertIn('id="mortal-live-panel"', html)
        self.assertIn("/api/mortal/branches", script)
        self.assertIn('"live-badge"', script)
        self.assertIn(".mortal-live-panel", css)
        self.assertIn("col-mortal", script)
        self.assertIn("mortal-verdict-cell", script)
        self.assertIn(".mortal-verdict-cell", css)

    def test_compliance_section_sits_between_games_and_legend(self):
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        games = html.index('class="panel games-panel"')
        compliance = html.index('class="panel compliance-panel"')
        legend = html.index('class="panel legend-panel"')
        self.assertLess(games, compliance)
        self.assertLess(compliance, legend)


if __name__ == "__main__":
    unittest.main()
