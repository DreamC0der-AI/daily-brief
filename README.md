# Daily Brief

A personal, non-commercial daily reading digest covering tech, AI, crypto and bio, in English and Chinese.
Live at https://dreamc0der-ai.github.io/daily-brief/

## Purpose and use

- **Personal use only.** This site is built for one reader. It is not a news service, carries no advertising, sells nothing, and collects no visitor data.
- **Non-commercial.** No revenue is generated from this site in any form.
- **Attribution.** Every story links to its original source. Stories are picked from publicly available RSS feeds and their text is fetched from the publishers' pages and machine-translated. Articles and images remain the property of their publishers; images are referenced from the publishers' own servers.
- **Takedown.** If you hold rights to any content shown here and want it removed, open an issue in this repository. It will be removed promptly, no questions asked.

## How it works

- `collect.py` fetches public RSS feeds listed in `feeds.json` once a day on GitHub Actions.
- `articles.py` picks the day's 20 stories, fetches their full text and machine-translates it (English ↔ Chinese) into `data/articles/`.
- `build.py` renders static HTML into `site/`, deployed to GitHub Pages.

Everything runs in the GitHub Action; nothing is written by hand. See `CLAUDE.md` for details.

## Disclaimer

Translations are automatic, provided as-is, and may contain errors. They are not advice of any kind. Always refer to the linked original article.
