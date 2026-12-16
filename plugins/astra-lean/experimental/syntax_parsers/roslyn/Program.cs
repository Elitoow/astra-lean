using System.Text.Json;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;

var sourceText = await Console.In.ReadToEndAsync();
var request = JsonDocument.Parse(sourceText).RootElement;
var file = request.GetProperty("file").GetString() ?? "source.cs";
var source = request.GetProperty("source").GetString() ?? "";
var tree = CSharpSyntaxTree.ParseText(source, path: file);
var root = await tree.GetRootAsync();
var declarations = new List<object>();
var imports = new List<object>();
var identifiers = new List<object>();
foreach (var node in root.DescendantNodesAndSelf()) {
    string? name = node switch {
        BaseTypeDeclarationSyntax x => x.Identifier.ValueText,
        DelegateDeclarationSyntax x => x.Identifier.ValueText,
        MethodDeclarationSyntax x => x.Identifier.ValueText,
        ConstructorDeclarationSyntax x => x.Identifier.ValueText,
        PropertyDeclarationSyntax x => x.Identifier.ValueText,
        FieldDeclarationSyntax x => null,
        NamespaceDeclarationSyntax x => x.Name.ToString(),
        FileScopedNamespaceDeclarationSyntax x => x.Name.ToString(),
        _ => null
    };
    if (node is FieldDeclarationSyntax field) foreach (var variable in field.Declaration.Variables)
        AddDeclaration(variable.Identifier.ValueText, "Field", variable.Span);
    else if (!string.IsNullOrEmpty(name)) AddDeclaration(name, node.Kind().ToString(), node.Span);
    if (node is UsingDirectiveSyntax u) imports.Add(new { specifier=u.Name?.ToString(), line=tree.GetLineSpan(u.Span).StartLinePosition.Line+1 });
    if (node is IdentifierNameSyntax id) identifiers.Add(new { name=id.Identifier.ValueText,
        line=tree.GetLineSpan(id.Span).StartLinePosition.Line+1, startOffset=id.SpanStart, endOffset=id.Span.End });
}
void AddDeclaration(string name, string kind, Microsoft.CodeAnalysis.Text.TextSpan span) =>
    declarations.Add(new { name, kind, start=tree.GetLineSpan(span).StartLinePosition.Line+1,
        end=tree.GetLineSpan(span).EndLinePosition.Line+1, startOffset=span.Start, endOffset=span.End });
var result = new { file, parseDiagnostics=tree.GetDiagnostics().Where(d=>d.Severity==DiagnosticSeverity.Error)
    .Select(d=>new { code=d.Id, line=d.Location.GetLineSpan().StartLinePosition.Line+1, message=d.GetMessage() }),
    declarations, imports, identifiers };
Console.Write(JsonSerializer.Serialize(result));
