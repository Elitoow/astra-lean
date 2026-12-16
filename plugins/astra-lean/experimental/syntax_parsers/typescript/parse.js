"use strict";
const ts = require("typescript");
let input = "";
process.stdin.setEncoding("utf8");
process.stdin.on("data", chunk => input += chunk);
process.stdin.on("end", () => {
  try {
    const request = JSON.parse(input);
    const file = request.file;
    const source = ts.createSourceFile(file, request.source, ts.ScriptTarget.Latest, true,
      /\.tsx$/i.test(file) ? ts.ScriptKind.TSX : /\.jsx$/i.test(file) ? ts.ScriptKind.JSX :
      /\.tsx?$/i.test(file) ? ts.ScriptKind.TS : ts.ScriptKind.JS);
    const declarations = [], imports = [], identifiers = [];
    const nameOf = node => node && node.name && node.name.text ? node.name.text : null;
    const kinds = new Set([ts.SyntaxKind.FunctionDeclaration, ts.SyntaxKind.ClassDeclaration,
      ts.SyntaxKind.MethodDeclaration, ts.SyntaxKind.InterfaceDeclaration,
      ts.SyntaxKind.TypeAliasDeclaration, ts.SyntaxKind.EnumDeclaration,
      ts.SyntaxKind.VariableDeclaration, ts.SyntaxKind.PropertyDeclaration]);
    const visit = node => {
      if (kinds.has(node.kind) && nameOf(node)) {
        const start = source.getLineAndCharacterOfPosition(node.getStart(source)).line + 1;
        const end = source.getLineAndCharacterOfPosition(node.end).line + 1;
        declarations.push({name:nameOf(node), kind:ts.SyntaxKind[node.kind], start, end,
          startOffset:node.getStart(source), endOffset:node.end});
      }
      if (ts.isImportDeclaration(node) || ts.isExportDeclaration(node)) {
        const spec = node.moduleSpecifier && ts.isStringLiteral(node.moduleSpecifier) ? node.moduleSpecifier.text : null;
        if (spec) imports.push({specifier:spec,line:source.getLineAndCharacterOfPosition(node.getStart(source)).line+1});
      }
      if (ts.isIdentifier(node)) identifiers.push({name:node.text,
        line:source.getLineAndCharacterOfPosition(node.getStart(source)).line+1,
        startOffset:node.getStart(source), endOffset:node.end});
      ts.forEachChild(node, visit);
    };
    visit(source);
    process.stdout.write(JSON.stringify({file, parseDiagnostics:source.parseDiagnostics.map(d=>({code:d.code,
      line:d.start===undefined?null:source.getLineAndCharacterOfPosition(d.start).line+1,
      message:ts.flattenDiagnosticMessageText(d.messageText," ")})), declarations, imports, identifiers}));
  } catch (e) { process.stderr.write(String(e)); process.exitCode=2; }
});
