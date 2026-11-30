# rssgen setup
1. Create a GitHub repo, upload these files.
2. Actions tab -> build-feeds -> Run workflow (first run creates the `gh-pages` branch).
3. Settings -> Pages -> Source: Deploy from branch -> `gh-pages` / root.
4. Your feeds: https://USER.github.io/REPO/master.xml  (and /feeds.opml for Feedly import)

## sites.txt
`url`                          auto-detect (Blogger Blog List gadget -> WP RSS widget -> native feed -> scrape)
`url | blogroll`               force the Blogger "Blog List" gadget
`url | wpwidget`               force WordPress RSS widget
`url | posted_on tz=America/New_York`   pages where each story says "Posted on: ..."
`url | diff`                   hand-edited link pages (new link = new item)
`url | links` / `comments`     generic link lists / comment lists
`url | https://real/feed.xml`  use this native feed
Check the "SUMMARY" at the end of the Action log to see which mode each site resolved to.
Debug one site locally: `python build_feeds.py --inspect URL blogroll`
