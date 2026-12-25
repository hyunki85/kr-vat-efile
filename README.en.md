# krvat

[한국어](README.md)

Builds, reads and checks the files that Korea's National Tax Service (NTS) Hometax site accepts for VAT returns (부가가치세 파일변환신고, "file conversion filing"). Use it as a Python library, a JSON command-line tool, or an MCP server for AI agents. Python 3.10+, no dependencies. Messages, summaries and form field names are in Korean, because the forms are.

> **This is an untested preview.** It follows the NTS file specification (November 2026 edition) and was compared field by field with real filings made by commercial accounting software. However, no file made by this tool has yet been confirmed to pass Hometax's own format and content validation. You are responsible for what you file.

It is not on PyPI yet. Run it from a checkout:

```bash
uvx --from . krvat schema --input                             # JSON Schema of the input ("--input simplified" for simplified taxpayers)
uvx --from . krvat build examples/restaurant.json --dry-run   # calculate and check only
uvx --from . krvat build examples/restaurant.json -o out      # write the file
uvx --from . krvat check out/*.101                            # check an existing file
uvx --from . krvat parse out/*.101                            # read a file as JSON
```

```python
import krvat

result = krvat.build(data)        # filename, bytes, records, summary, issues; nothing is written
krvat.errors(result["issues"])    # what must be fixed; unusable input raises krvat.KrvatError with .issues
krvat.check("some.101")           # list of issues
```

MCP (stdio), for Claude Code:

```bash
claude mcp add krvat -- uvx --from /full/path/to/kr-vat-efile krvat mcp
```

For other clients, use `"command": "uvx"` and `"args": ["--from", "/full/path/to/kr-vat-efile", "krvat", "mcp"]` under `mcpServers`. The `build` tool only previews unless you pass `out_dir`, and no tool overwrites a file or submits anything to Hometax. Tool results go to the AI service you connect, and filings contain resident registration numbers.

**Covered:** regular preliminary and final returns, monthly early refunds and late returns (with late-filing and late-payment penalties) for general taxpayers, zero-rated sales with export statements, property rental statements, the yearly final return for simplified taxpayers, totals from card purchase lists (CSV or xlsx), and reading or writing 115 of the 116 record types in the specification.

**Not covered:** amended returns, closure mid-period, preliminary or late returns for simplified taxpayers, industries that must attach a cash sales statement, 2027 rule changes not yet confirmed (these stop with `RULE_EXPIRED`), submission to Hometax, file encryption, and deciding whether a purchase is deductible.

MIT license. Written only from the public NTS specification and Korean law. See [CONTRIBUTING.md](CONTRIBUTING.md) (Korean).
