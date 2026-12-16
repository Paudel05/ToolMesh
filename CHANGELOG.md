# Changelog

## Unreleased

- A run that cannot establish an MCP session now scores 0 instead of a partial score.
- Documented how to run npm-installed MCP servers on Windows.

## 0.2.0

- Added stdio, Streamable HTTP, and legacy SSE transports with per-server
  configuration, authentication, and timeouts.
- Added registry-backed MCP checks, safe tool execution, weighted scoring,
  failure diagnostics, regression comparison, and downloadable reports.
- Added the `toolmesh` CLI with console, JSON, JUnit XML, Markdown, and HTML
  reports, score gates, and baseline regression checks.
- Added a GitHub Actions composite action, an SVG compatibility badge, and
  filters for saved reports.
- Added preview-first imports for Claude Desktop, Cursor, and VS Code configs.
- Added editable package installation, the `toolmesh` console command, and
  Windows/Linux CI coverage.
- Dropped Python 3.10 support; Python 3.11 or newer is required.

## 0.1.0

- Initial local dashboard, stdio transport, demo server, and run history.
