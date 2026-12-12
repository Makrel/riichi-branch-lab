# Third-Party Notices

This file lists third-party software and materials used by RIICHI Branch Lab.
It is not legal advice. The project code is licensed under AGPL-3.0-only; see
`LICENSE`. A Russian summary of restricted materials is in
`MATERIALS-RESTRICTIONS.md`. Third-party components remain under their own licenses.

## Runtime dependencies

| Component | Version | License | Copyright / notes |
|---|---|---|---|
| `pyriichi` | 0.1.1 | MIT | PyRiichi Contributors; installed from PyPI via `release/requirements.txt`. Used for riichi rules, hands and actions. |
| `mahjong` | 2.3.0 | MIT | Installed from PyPI via `release/requirements.txt`. Used for shanten calculation (standard, chiitoitsu, kokushi). |
| Python | 3.x | PSF License | Runtime interpreter, not vendored. |

Both Python dependencies are MIT-licensed and are compatible with the
project's AGPL-3.0-only licensing. Their full license texts are available in
the installed package metadata and on their PyPI pages.

## Vendored code

| Component | License | Copyright / notes |
|---|---|---|
| `release/vendor/mjlog2mjai` | MIT | Copyright (c) 2017 moto. Full license text: `release/vendor/mjlog2mjai/LICENSE`. Used for parsing Tenhou MJLOG data. |
| `tools/mjs_to_mjai_lite` | Apache-2.0 | Adapted from [NikkeTryHard/tenhou-to-mjai](https://github.com/NikkeTryHard/tenhou-to-mjai), Copyright the project authors. Full license text: `tools/mjs_to_mjai_lite/LICENSE`; attribution: `tools/mjs_to_mjai_lite/NOTICE.md`. Converts Mahjong Soul `GameDetailRecords` to MJAI. |
| `release/web/userscripts/majsoul-branchlab.user.js` | MIT (decoder/converter parts), AGPL-3.0-only (project modifications) | The Mahjong Soul WebSocket capture, protobuf decoder, game parser and tenhou.net/6 converter are adapted from [AsaChiri/majsoul-naga](https://github.com/AsaChiri/majsoul-naga) (MIT, downloaded 2026-12-09). The NAGA submission, cookie access and credential-related code were removed; the local Branch Lab import and UI are project modifications. Full MIT text: `release/web/userscripts/AsaChiri-majsoul-naga.LICENSE`. |

The MIT notices for `mjlog2mjai` and the adapted userscript must be preserved
when redistributing those components or substantial portions of them.

## Assets and data not covered by AGPL

The following materials may be present in the repository, locally, or in the
running application, but are **not automatically relicensed** under AGPL. Their rights remain with
their respective authors, publishers or data providers.

### Tile images

The web UI uses **PNG tile renders derived from the `riichi-mahjong-tiles` set
by FluffyStuff**, in both the `Regular` and `Black` variants. Each PNG is a
composite of that set's `Front.png` tile body and the corresponding face
export. The face symbol is reduced to 84% and centered, then the finished tile
is downscaled to 180×240:

- `release/web/assets/tiles/Regular/*.png`
- `release/web/assets/tiles/Black/*.png`
- source: <https://github.com/FluffyStuff/riichi-mahjong-tiles>
- vendored commit: `26e127ba2117f45cdce5ea0225748cc0cfad3169`
  (2024-06-15, «Update license to public domain»)
- license: **CC0 1.0 Universal** (public-domain dedication); the upstream
  license notice is preserved in
  `release/web/assets/tiles/FLUFFYSTUFF-LICENSE.md`:
  <https://creativecommons.org/publicdomain/zero/1.0/>

CC0 imposes no attribution requirement. The source and license are credited
voluntarily in the UI and in this file. These PNG renders are **not** licensed
under the project's AGPL-3.0-only license; they remain available under CC0 1.0.

The previous SVG/GIF tile variants (including GIFs from the Tesuji club's
game-set page) have been **removed from the project**. The UI uses only the
CC0 FluffyStuff PNG renders listed above; no legacy tile files are shipped or
kept for the application.

### Tenhou game logs

`release/games/*.mjlog` are sample Tenhou game records used locally as test
fixtures and demo data. **They must not be published under any license.**
Tenhou game logs may be subject to Tenhou's terms of use and may contain
player names or other in-game information.

The directory is excluded by `.gitignore` (`release/games/` and `*.mjlog`) and
has been removed from the current `main` history. The files remain on disk only for
running tests and the local demo. Do not add them back to the repository or
any public release.

### Mahjong Soul logs

`release/games/*.json` may contain individual Mahjong Soul replays imported by
the user through the browser userscript. They are local research data and
**must not be published or redistributed**. They remain subject to Mahjong
Soul's terms of service and to the rights of the players and the service
operator. The userscript does not ask for, read or store Mahjong Soul
passwords or access tokens; it forwards only the replay opened in the user's
already logged-in browser to the local Branch Lab server.

The `release/games/` directory is excluded by `.gitignore`; do not add imported
JSON logs to the repository or any public release.

### Calibrated statistical constants

`release/riichi_lab/houou_tables.py` contains a small set of aggregate numeric
facts (danger percentages, wait-shape win rates, fold costs, open-tenpai
chances, All Last probabilities, safety bands). They were hand-selected from:

- [`chienshyong/houou-statistics`](https://github.com/chienshyong/houou-statistics),
  an analysis of 893,440 Tenhou Houou hanchan (2016–2020); the repository
  states no license (it is a fork of `Euophrys/houou-analysis`, MIT);
- `wait_winrates.csv`, a public table derived from the Path of Houou analyses
  (1.2M riichi hands).

Only individual numeric facts are reproduced, not the source tables, text or
arrangement. The upstream repositories' terms and Tenhou's terms of use still
apply to their contents; verify them before redistribution. These constants
are **not** relicensed under the project's AGPL-3.0-only license.

### Research corpus

`research/` is **excluded from the Git repository** by `.gitignore` and is
kept only as a local research archive. It contains notes, summaries,
quotations and translations of third-party books, articles, blog posts and
forum materials. Those third-party texts are **not relicensed** under AGPL;
rights remain with their authors and publishers.

A significant part of the translations and articles comes from the Tesuji
club's «Статьи и переводы» section:

- <https://tesuji-club.ru/stati-i-perevodi/>

The club states that the materials are free to read but may not be used
without its permission, and that no commercial-use rights were granted.
Permission from the club does not replace permission from the original authors
and publishers of the translated books/articles. Do not publish these
translations without written permission from all relevant rights holders.

Contact for permission questions (published on the Tesuji contacts page):
`konishchev@tesuji-club.ru` (club manager), VK: <https://vk.com/tesuji>.
Phone numbers are deliberately omitted from this repository.

The raw source archive `_research/` and subagent reports `subagent-results/`
are also excluded from the Git repository by `.gitignore`.

### Input 3D assets

`inputs/` (3D tile models, textures and reference images) is excluded from the
Git repository by `.gitignore` and is not part of the published source tree.

## License scope

- AGPL-3.0-only applies to the project's original software code, tests and
  original documentation to the extent they are protectable by copyright.
- CC0-1.0 applies to the FluffyStuff-based tile PNGs in
  `release/web/assets/tiles/Regular/` and `release/web/assets/tiles/Black/`.
  They are not covered by the project's AGPL grant.
- MIT applies to the listed Python dependencies, the vendored `mjlog2mjai`
  code and the adapted userscript decoder/converter parts, with their own
  notices preserved.
- Apache-2.0 applies to `tools/mjs_to_mjai_lite`, adapted from
  `NikkeTryHard/tenhou-to-mjai`; its license and notice are kept beside the
  source.
- Third-party research texts and Tenhou/Mahjong Soul data are excluded from the
  AGPL grant and require separate permission for redistribution. The legacy
  tile variants have been removed; only CC0 FluffyStuff PNGs remain.

This notice is provided for transparency and is not a legal opinion. If you
plan a public release, review the asset and research-material questions above
with the relevant rights holders.