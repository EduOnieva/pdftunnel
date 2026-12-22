# pdftunnel

Publish PDFs from a folder through a Cloudflare Tunnel, with a small panel to upload them.
Two containers from one image, nothing published on your network.

The [README](https://github.com/EduOnieva/pdftunnel#readme) is the front page: what it does,
the quick start, the tables of settings. This wiki holds the longer guides.

## Setting up

- [[Installation]]: the compose file, before the first start, the folders and their owner,
  secrets, the hardening, image tags and updating.
- [[Cloudflare]]: the tunnel and its entries, the cache and the Cache Rule, Cloudflare Access.
- [[Configuration]]: every environment variable, `config.yaml`, `route.yaml`.
- [[The panel]]: the password, where it must and must not be reachable, a document that
  opens at a time, the trash, the log.
- [[The list page]]: `pages.yaml` with every key, the pictures, search engines, your own
  stylesheet and fonts.
- [[Behind a reverse proxy]]: without the built-in connector, and the visitor's address.
- [[Upgrading]]: within 2.x, nothing to do; from 1.x, `pdftunnel migrate` and the way back.

## Running it

- [[Operations]]: replacing a file, logs, counters, the CLI, two machines, backing up.
- [[Troubleshooting]]: message by message.
- [[API]]: the status endpoint, with widgets for Homepage and Home Assistant.

## The project

- [[Development]]: code layout, tests, CI, the release flow.
- [Changelog](https://github.com/EduOnieva/pdftunnel/blob/main/CHANGELOG.md) and
  [security policy](https://github.com/EduOnieva/pdftunnel/blob/main/SECURITY.md).
