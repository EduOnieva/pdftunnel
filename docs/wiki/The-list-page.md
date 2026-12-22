# The list page

A list page is the page at `/` of one host name: a title, a few links, and one card per
document that you chose to show there. It is made for a phone first, runs no JavaScript and
loads nothing from another site: no web fonts, no counters, no embedded players.

A host name gets a list page when it has a block in `config/site/pages.yaml`. Without the
file, or without a block for it, `/` under that name is "not found" (unless a document lives
there: a document at `/` wins over the page).

```bash
docker run --rm eduonieva/pdftunnel print-example-pages > config/site/pages.yaml
```

prints an example with every key and a comment on each. Nothing writes this file for you, and
the panel never changes it.

## pages.yaml

```yaml
docs.example.com:
  title: Free guides
  intro: Download them, keep them on your phone and share them.
  description: Free guides in PDF.
  language: en
  logo: logo.png
  logo_dark: logo-dark.png
  image: preview.png
  theme: auto
  colors:
    accent: "#C2185B"
  colors_dark:
    accent: "#F06292"
  links:
    - name: Example Social
      url: https://social.example/someone
      text: Follow me on Example Social
      icon: social.svg
      icon_dark: social-dark.svg
    - name: Example Video
      url: https://video.example/@someone
  labels:
    video: Video
    empty: Nothing published yet.
  order: newest
  listed_by_default: true
  search_engines: true
  footer: "(c) Example"
```

One block per host name. The name must be one of `hosts:` in `config.yaml`. Give each name
once: with the same name twice, YAML keeps the last block and says nothing.

| Key | Default | Detail |
|---|---|---|
| `title` | required | The heading and the browser tab. 1 to 80 characters |
| `intro` | | Under the title. Up to 300 characters |
| `description` | `intro`, then `title` | For search engines and link previews. Up to 300 |
| `language` | `site.language` | `en` or `es` |
| `logo` | | A picture in `site/`: above the title, 72 px high, and the tab's icon |
| `logo_dark` | `logo` | A picture in `site/`: the logo above the title in the dark look. Needs `logo`. Since 2.1 |
| `image` | | A picture in `site/` for link previews. PNG, JPEG or WebP, not SVG |
| `theme` | `auto` | `auto` follows the device; `light`; `dark` |
| `colors` | see below | Any of `accent`, `background`, `card`, `text`, `muted`, `border`, each written `"#RRGGBB"` |
| `colors_dark` | see below | The same names, for the dark look |
| `links` | none | Up to 8, shown in this order. The first one is the large button |
| `links[].name` | required | Its name in the footer. 1 to 30 characters |
| `links[].url` | required | Starts with `https://`. Up to 500 characters |
| `links[].text` | the name | The button's text. Up to 60 |
| `links[].icon` | | A picture in `site/`, 24 px, shown exactly as the file is |
| `links[].icon_dark` | `icon` | A picture in `site/`: the icon in the dark look. Needs `icon`. Since 2.1 |
| `labels.video` | by language | The text of a card's video link. Up to 20 |
| `labels.empty` | by language | Shown when no document is on the page. Up to 120 |
| `order` | `newest` | `newest`, `oldest` (by the day the document was made) or `title` |
| `listed_by_default` | `true` | Where the panel's tick "On the list page" starts for this host name |
| `search_engines` | `true` | `false`: the page asks search engines not to index it |
| `footer` | | One small line at the bottom. Up to 200 |

Every text is plain text on one line. There is no HTML and no Markdown in this file, and
every text is escaped on the page.

The default colours:

| | Light | Dark |
|---|---|---|
| `background` | `#F4F5F7` | `#0F1115` |
| `card` | `#FFFFFF` | `#181B22` |
| `text` | `#15171C` | `#F3F4F6` |
| `muted` | `#5A6170` | `#A7ADB8` |
| `border` | `#E2E5EA` | `#2B303B` |
| `accent` | `#C2185B` | the light accent on the large button, and a lighter mix of it for links |

The text on the large button is white or near-black, whichever reads better on your accent.
`pdftunnel check-config` warns when a pair of your colours has too little contrast to read
well; it never refuses. It warns about the looks that the page can show: with `theme: light`
it says nothing about the dark colours, and the other way round.

## What is on the page

From top to bottom: the logo, the title and the intro, the links as buttons, the cards, and a
footer with the links again as small text.

A document has a card when it belongs to this host name, is switched on, is not broken, has
`listed: true`, and its file is there. One with a start time has its card from that moment
on. A folder document also needs `listing: true`. The
whole card is the link to the document; it shows the title, the `description` when there is
one, and a link to the `video` when there is one. A card shows no file size, no date and no
count.

A document made by hand without `created` counts as the oldest. A document that opened at a
set time (`starts_on`) counts from that moment, not from its upload: it is the newest when
it opens.

## Pinned cards

Up to three documents can be **pinned to the top**, as on a social network: the pinned cards
come first, the one pinned last on top, and each carries a small "Pinned" mark. All the other
cards follow in the page's `order`.

- In the panel, a document's page has the button "Pin to the top", and "Unpin" once it is
  pinned. The button is there for a document that is on a list page.
- A fourth pin is refused with a line that names the three. Nothing is unpinned by itself:
  you choose which one goes.
- To move a pinned card to the very top, unpin it and pin it again.
- A pinned document that is switched off or taken off the list keeps its pin, without showing
  it and without counting as one of the three. Back on the page, it is pinned again.
- By hand it is the key `pinned` in `route.yaml`, with a time ([[Configuration]]).

## The tick in the panel

"On the list page" in the panel is the document's `listed` value.

- **Ticked:** the document has a card on its host name's list page, and it is open to search
  engines.
- **Not ticked:** it is on no page, and its answers carry `X-Robots-Tag: noindex`.

`listed_by_default` only says where the tick starts when a new document is made for that host
name; for a host name without a list page it starts unticked. A ticked document is on the page
at the next visit: the page is sent with `no-cache`.

**A document on the page is public.** The card is a link to it, for every visitor and every
search engine, whatever its address looks like.

## Search engines

The page and its listed documents are open to search engines, unless `search_engines` is
`false` (the page then asks not to be indexed) or a document's tick is off (that document
then asks the same). Both are requests that well-behaved search engines follow. They are not
a lock.

## The pictures

`logo`, `logo_dark`, `image` and a link's `icon` and `icon_dark` name files that you put into
`config/site/`, next to `pages.yaml`:

- a plain file name: letters, digits, `.`, `_` and `-`, up to 100 characters, starting
  with a letter or a digit;
- ending in `.svg`, `.png`, `.jpg`, `.jpeg` or `.webp`.

They are served at `/_pdftunnel/site/<name>`. The only other files served from that folder
are fonts for your own stylesheet (below); `pages.yaml` itself never is. A picture that is named but is not there is left out (no logo,
a button without its icon) and reported in the log and by `check-config`; the page still
works. A picture that arrives later is on the page at the next visit.

### A second picture for the dark look

A picture is shown exactly as the file is, in both looks. One that fits the light look can
vanish in the dark one: a dark logo on a dark background, a white icon on a light button. Give
such a picture a second file with `logo_dark` or a link's `icon_dark`:

| `theme` | What the page shows |
|---|---|
| `light` | `logo` and `icon` only |
| `dark` | `logo_dark` and `icon_dark`; where there is none, `logo` and `icon` |
| `auto` | The visitor's browser takes the dark file when the device asks for the dark look, and the other one otherwise. It fetches one of the two |

- `logo` and `icon` are the fallback, so `logo_dark` needs `logo` and `icon_dark` needs `icon`:
  the dark key alone is a problem of the block.
- A dark picture that is named but is not in `site/` is reported, and the page shows the other
  one in its place. With `theme: auto`, a picture whose `logo` or `icon` file is not there is
  left out in both looks: a browser without a dark look would have nothing to show.
- The large button is in your accent colour in both looks. An icon there must read on
  `colors.accent` and on `colors_dark.accent`.
- **The tab's icon is always `logo`.** Browsers do not agree on a second tab icon. An SVG logo
  can carry its own `@media (prefers-color-scheme: dark)` rule, which some browsers follow in
  the tab.

### Icons of social networks

**pdftunnel ships no pictures, and in particular no logos of social networks.** An icon is a
file that you put into `site/` yourself. Each network publishes its own logo files on its own
brand pages, with its own rules for them: some forbid recolouring, some ask for permission.
Get the files there; the rules that come with them are yours to follow. The page shows an
icon exactly as the file is, with no recolouring, for that reason.

## A broken edit

This file never stops the documents.

- A mistake in one block breaks only that host name's page. At startup that name has no page;
  while running it keeps its last good one.
- Each problem is logged once, with its place: `site/pages.yaml: docs.example.com:
  links[0].url: must start with https://`. Search the log for `pages.yaml`.
- After every change one line says how many pages work: `List pages: 1 working, 0 broken`.
- `pdftunnel check-config` prints the same lines without starting anything. For a broken
  block it also names the pictures that are missing and the colour pairs that read badly, as
  far as the block can be read, so that one run shows everything there is to repair.
- A change is in use 2 to 4 seconds after it was saved ([[Configuration]]).

## Looking at a page before its name is public

A host name shows its list page only once requests under that name reach pdftunnel. To see the
page before that, with the name in `hosts:` and its block in `pages.yaml`:

```bash
docker exec pdftunnel pdftunnel print-page --host docs.example.com > page.html
```

Open `page.html` in a browser. It is one file that stands alone: the stylesheets are inside
it, `custom.css` too, and so are the pictures of `site/`, the ones that `custom.css` names as
`url("site/<name>")` included. It shows both looks: switch the device or the browser to dark.

- The command only reads. It starts nothing, opens no port and writes no file: the `>` is
  yours.
- A card's link is written with `https://<name>` in front; it works once the name is public.
- It is the same page, but not byte for byte what is served, and a browser applies no
  `Content-Security-Policy` to a file opened from a disk. What that header would refuse (a
  picture or a font from another site) still shows here.
- Without a working page for the name, it says why and prints nothing: the name is not in
  `hosts:`, it has no block, or the block's problems.
- When a document lives at `/` under that name, it says so: visitors get the document, not
  the page.

## Your own stylesheet

`config/custom.css`, when it exists, is loaded after the page's own stylesheet
(`/_pdftunnel/page.css`) and after the colours of `pages.yaml`. The same file is also loaded
on the folder listings, which have different markup. A `custom.css` written for the 1.x pages
has rules for `main` and `h1` that now hit a list page as well: check it before you keep it.

Since 2.1 the file may live in `config/site/custom.css` instead, next to `pages.yaml`.

- `config/custom.css` comes first. The one in `site/` is used when that one is not there;
  with both, `check-config` says that the one in `site/` is not used.
- Either way it is served at `/_pdftunnel/custom.css`, and read for every request: a changed
  file is in use at the next visit, with no restart.
- **Why `site/`:** Docker shows a file that is mounted alone with its old content after an
  editor or a deploy replaces it, until the container restarts. `site/` is mounted as a
  folder, so a replaced file is seen at once.
- `site/` serves pictures and fonts, and never a stylesheet: `/_pdftunnel/site/custom.css` is
  "not found".

### What a stylesheet can load

Every page says, in its `Content-Security-Policy`, what a browser may load for it:

```
default-src 'none'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'
```

So a stylesheet can use pictures and fonts **from `site/`**, and nothing from another site: a
font or a picture with an `https://` address of somebody else is refused by the browser.
Addresses are written from where `custom.css` is served, so a file of `site/` is
`url("site/<name>")`.

**A picture behind the page** (this already worked in 2.0):

```css
body {
  background-image: url("site/paws.svg");
  background-size: 120px;
}
```

**Your own lettering** (since 2.1): put the font into `site/` as a `.woff2` file, under a
plain name like a picture's, and name it in `custom.css`:

```css
@font-face {
  font-family: "Round";
  src: url("site/round.woff2") format("woff2");
}
body { font-family: "Round", system-ui, sans-serif; }
```

- `.woff2` is the only ending for a font. Another format (`.ttf`, `.otf`, `.woff`) is
  converted first; a browser too old for `.woff2` shows the next font of the list.
- pdftunnel ships no font. A font has a licence, as a logo has rules: it is yours to follow.
- A font can be large. One file with the letters you need keeps the page quick.
- A rule inside `@media (prefers-color-scheme: dark)` follows the device, not `theme:`. With
  `theme: light` or `dark`, write the rule without it.

### What a stylesheet can rely on

These names of the list page stay as they are through every 2.x version:

| What | Name |
|---|---|
| The whole page | `.page` |
| The top: logo, title, intro, links | `.head`, `.logo`, `h1`, `.intro`, `.links` |
| A link's button; the large first one | `.button`, `.button.primary` |
| The cards; one card; its title and the link over it | `.cards`, `.card`, `.card h2`, `.open` |
| The marks "Pinned" and "login"; the video link | `.badge`, `.video` |
| The text when there is no card; the footer | `.empty`, `.foot` |
| The colours, as variables | `--bg`, `--card`, `--text`, `--muted`, `--border`, `--accent`, `--accent-text`, `--ink` |

Anything else in the page's markup may change. The folder listings have their own, older
markup ([[Configuration]]).
