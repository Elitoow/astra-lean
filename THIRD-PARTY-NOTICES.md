# Third-Party Notices and Runtime Dependencies

Astra Lean's core CLI, Studio/Band servers, and benchmark lab use **Python 3.10+ standard library only** with zero third-party Python packages required.

Optional language-specific symbol parsers (not bundled with build artifacts or `node_modules`) rely on external toolchains if enabled:

1. **TypeScript Parser (optional)**
   - **Dependency:** `typescript` `5.9.3` (Apache-2.0 License), declared in the parser lockfile.
   - **Installation:** Run `npm ci` inside the parser directory when using the TypeScript AST parser. `node_modules` is intentionally excluded from this repository.

2. **Roslyn C# Parser (optional)**
   - **Dependency:** Local **.NET SDK** (MIT License) to build/run the Roslyn source-only parser.
   - **Build artifacts:** `bin/` and `obj/` outputs are intentionally excluded.

3. **Benchmark / Arena Compatibility**
   - No third-party plugin or competitor source code is bundled in this repository.
