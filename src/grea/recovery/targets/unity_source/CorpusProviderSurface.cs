// Invoked only for explicitly reviewed, hash-pinned provider ABI migrations.
internal static class CorpusProviderSurface
{
    private static string Signature(ISymbol member)
    {
        var format = SymbolDisplayFormat.CSharpErrorMessageFormat.WithMiscellaneousOptions(SymbolDisplayMiscellaneousOptions.EscapeKeywordIdentifiers);
        string result = member is IMethodSymbol m ? m.ReturnType.ToDisplayString(format) :
            member is IFieldSymbol f ? f.Type.ToDisplayString(format) :
            member is IPropertySymbol p ? p.Type.ToDisplayString(format) :
            member is IEventSymbol e ? e.Type.ToDisplayString(format) : "";
        return member.Kind + "|" + member.IsStatic + "|" + member.ToDisplayString(format) + "|" + result;
    }

    private static HashSet<string> PublicMembers(INamedTypeSymbol type)
    {
        return type.GetMembers().Where(m => m.DeclaredAccessibility == Accessibility.Public)
            .Select(Signature).ToHashSet(StringComparer.Ordinal);
    }

    private static TypeDefinitionHandle FindType(MetadataReader reader, string name)
    {
        return reader.TypeDefinitions.Single(h => {
            var type = reader.GetTypeDefinition(h);
            string ns = reader.GetString(type.Namespace);
            return type.GetDeclaringType().IsNil && (ns.Length == 0 ? "" : ns + ".") + reader.GetString(type.Name) == name;
        });
    }

    private static string BaseName(MetadataReader reader, EntityHandle handle)
    {
        if (handle.IsNil) return "";
        if (handle.Kind == HandleKind.TypeReference) {
            var type = reader.GetTypeReference((TypeReferenceHandle)handle);
            return reader.GetString(type.Namespace) + "." + reader.GetString(type.Name);
        }
        if (handle.Kind == HandleKind.TypeDefinition) {
            var type = reader.GetTypeDefinition((TypeDefinitionHandle)handle);
            return reader.GetString(type.Namespace) + "." + reader.GetString(type.Name);
        }
        throw new InvalidDataException("Unsupported generic provider base type");
    }

    public static string Restore(JsonElement recipe, string output, List<MetadataReference> references,
        List<MetadataReference> originalContext, List<object> receipts)
    {
        string target = recipe.GetProperty("target").GetString();
        string source = recipe.GetProperty("original").GetString();
        string name = System.Reflection.AssemblyName.GetAssemblyName(target).Name;
        if (System.Reflection.AssemblyName.GetAssemblyName(source).FullName != System.Reflection.AssemblyName.GetAssemblyName(target).FullName)
            throw new InvalidDataException("Provider and original assembly identities differ: " + name);
        var options = new CSharpCompilationOptions(OutputKind.DynamicallyLinkedLibrary, metadataImportOptions: MetadataImportOptions.All);
        INamedTypeSymbol Lookup(string file, List<MetadataReference> context, string typeName)
        {
            var reference = MetadataReference.CreateFromFile(file);
            var rest = context.Where(r => Path.GetFileNameWithoutExtension(r.Display) != name);
            var compilation = CSharpCompilation.Create("SurfaceInspection", references: rest.Append(reference), options: options);
            return ((IAssemblySymbol)compilation.GetAssemblyOrModuleSymbol(reference)).GetTypeByMetadataName(typeName);
        }
        byte[] bytes = File.ReadAllBytes(target);
        var types = recipe.GetProperty("types").EnumerateArray().Select(t => t.GetString()).OrderBy(s => s, StringComparer.Ordinal).ToArray();
        using var sourceFile = File.OpenRead(source);
        using var sourcePe = new PEReader(sourceFile);
        var sourceMetadata = sourcePe.GetMetadataReader();
        using (var stream = new MemoryStream(bytes, false))
        using (var reader = new PEReader(stream))
        {
            var headers = reader.PEHeaders;
            var metadata = reader.GetMetadataReader();
            if (!metadata.IsAssembly || !metadata.GetAssemblyDefinition().PublicKey.IsNil ||
                !headers.CorHeader.Flags.HasFlag(CorFlags.ILOnly) || headers.CorHeader.Flags.HasFlag(CorFlags.StrongNameSigned) ||
                headers.CorHeader.ManagedNativeHeaderDirectory.Size != 0 || headers.PEHeader.CertificateTableDirectory.Size != 0)
                throw new InvalidDataException("Visibility migration requires an unsigned managed provider: " + name);
            var offsets = new List<int>();
            foreach (string full in types)
            {
                var original = Lookup(source, originalContext, full);
                var current = Lookup(target, references, full);
                if (original == null || current == null || original.ContainingType != null || current.ContainingType != null ||
                    original.DeclaredAccessibility != Accessibility.Public || current.DeclaredAccessibility != Accessibility.Internal ||
                    original.Arity != current.Arity)
                    throw new InvalidDataException($"Original public type and target ABI do not match: {full} ({original?.TypeKind}/{original?.DeclaredAccessibility} -> {current?.TypeKind}/{current?.DeclaredAccessibility})");
                var missing = PublicMembers(original).Except(PublicMembers(current)).ToArray();
                if (missing.Length > 0) throw new InvalidDataException("Target provider lacks public members on " + full + ": " + string.Join(", ", missing));
                var handle = FindType(metadata, full);
                var previous = sourceMetadata.GetTypeDefinition(FindType(sourceMetadata, full));
                var updated = metadata.GetTypeDefinition(handle);
                const System.Reflection.TypeAttributes shape = System.Reflection.TypeAttributes.ClassSemanticsMask | System.Reflection.TypeAttributes.LayoutMask;
                if ((previous.Attributes & shape) != (updated.Attributes & shape) ||
                    BaseName(sourceMetadata, previous.BaseType) != BaseName(metadata, updated.BaseType))
                    throw new InvalidDataException("Original and target provider type definitions differ: " + full);
                int position = headers.MetadataStartOffset + metadata.GetTableMetadataOffset(TableIndex.TypeDef) +
                    (MetadataTokens.GetRowNumber(handle) - 1) * metadata.GetTableRowSize(TableIndex.TypeDef);
                if ((bytes[position] & 7) != 0) throw new InvalidDataException("Target visibility metadata differs: " + full);
                offsets.Add(position);
            }
            var mvid = metadata.GetModuleDefinition().Mvid;
            int guidOffset = headers.MetadataStartOffset + metadata.GetHeapMetadataOffset(HeapIndex.Guid) + 16 * (MetadataTokens.GetHeapOffset(mvid) - 1);
            if (!bytes.AsSpan(guidOffset, 16).SequenceEqual(metadata.GetGuid(mvid).ToByteArray()))
                throw new InvalidDataException("Provider module identity mismatch");
            // Change only the TypeDef visibility bits and assign the derived module a distinct deterministic MVID.
            foreach (int offset in offsets) bytes[offset] |= 1;
            SHA256.HashData(bytes).AsSpan(0, 16).CopyTo(bytes.AsSpan(guidOffset, 16));
        }
        string filename = Path.GetFileName(target);
        string path = Path.Combine(output, "ProviderReferences", filename);
        Directory.CreateDirectory(Path.GetDirectoryName(path));
        File.WriteAllBytes(path, bytes);
        receipts.Add(new { assembly = name, types, originalSha256 = recipe.GetProperty("originalSha256").GetString(),
            reviewSha256 = recipe.GetProperty("reviewSha256").GetString(), targetSha256 = recipe.GetProperty("targetSha256").GetString(),
            path = "ProviderReferences/" + filename, sha256 = Convert.ToHexString(SHA256.HashData(bytes)).ToLowerInvariant() });
        return path;
    }
}
