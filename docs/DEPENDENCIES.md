# Alpha local parser dependencies

The core Astra Lean plugin has no Python package installation step. Optional syntax-based code preparation uses local parsers:

- Python uses the standard-library `ast` module.
- C# uses the locally installed .NET 10 SDK. Qualification host: SDK 10.0.403. The parser builds from source on demand; machine-specific `bin` and `obj` outputs are not distributed.
- JavaScript/TypeScript uses TypeScript 5.9.3 from the included lockfile. Before registering this source tree in a local test marketplace, run from `plugins/astra-lean/experimental/syntax_parsers/typescript`:

  ```powershell
  npm ci --ignore-scripts --no-audit --no-fund
  ```

This installs into this directory only. No global install is required. If a parser runtime or dependency is unavailable, symbol preparation returns `incomplete` and preserves access to the original file; it must not treat missing parser output as an empty result. The TypeScript dependency tree is deliberately omitted from the clean Alpha package and can be restored from the committed lockfile.

Qualification used Node.js 26.13.0 and npm 11.20.0 on Windows. The package does not currently pin these host versions via a runtime manager.
