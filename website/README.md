# Teckli website

Plain HTML, CSS and JavaScript with no libraries. Serve this folder as the site root.

- Edit words in `src/content.py`, layout in `src/build.py` and `src/sections/`, styles in `src/teckli.css`, behaviour in `src/teckli.js`.
- Comparisons, the guide, several locations, what's new and legal pages: `src/support.py`, with their facts in `tools/compare_pages.py` and `tools/legal/`.
- Then run `python3 website/src/build.py` from the repo root. It writes every page, `404.html`, `sitemap.xml`, `robots.txt`, `llms.txt` and `site.webmanifest`, and stops if a file is missing or a price differs from `site.config.js`. Don't edit the built pages.
- App links and the demo form are set in `site.config.js`. With no endpoint set, the form opens the visitor's email app.
- Preview: `python3 -m http.server 8080 --directory website`, then open http://localhost:8080.

Before launch: fill in the `[[...]]` details in `tools/legal/`, confirm the domain (`SITE` in `src/build.py`) and mailboxes, and recheck competitor prices.

The previous website is in `archive/website-2026/`. It is outside this folder, so it is never served.
