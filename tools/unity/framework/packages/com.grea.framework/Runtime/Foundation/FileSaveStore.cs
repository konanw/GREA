using System;
using System.IO;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using Grea.Foundation.Contracts;

namespace Grea.Foundation.Runtime
{
    // Trusted application-owned root. Payload is an opaque versioned DTO. One process writes at a time: a writer
    // that may share the save with another process holds Lock() around its read and write.
    public sealed class FileSaveStore : ISharedSaveStore, IRecoverableSaveStore
    {
        public const int DefaultMaxBytes = 1024 * 1024;
        readonly string path;
        readonly int maxBytes;
        public FileSaveStore(string root, string playerNamespace, string qaNamespace, bool qa)
            : this(root, playerNamespace, qaNamespace, qa, DefaultMaxBytes) { }
        // maxBytes bounds the UTF-8 payload; a local storage holding a whole game's state needs more than the default.
        public FileSaveStore(string root, string playerNamespace, string qaNamespace, bool qa, int maxBytes)
        {
            if (maxBytes < 1) throw new ArgumentOutOfRangeException(nameof(maxBytes));
            this.maxBytes = maxBytes;
            Check(playerNamespace); Check(qaNamespace);
            if (string.Equals(playerNamespace, qaNamespace, StringComparison.OrdinalIgnoreCase))
                throw new ArgumentException("QA namespace must differ from player namespace");
            if (!Path.IsPathRooted(root)) throw new ArgumentException("Save root must be absolute");
            path = Path.Combine(root, qa ? qaNamespace : playerNamespace, "save.v1");
        }
        static void Check(string value)
        {
            if (value == null || !Regex.IsMatch(value, @"\A[a-z][a-z0-9-]{0,47}\z") ||
                Regex.IsMatch(value, @"\A(con|prn|aux|nul|com[0-9]|lpt[0-9])\z"))
                throw new ArgumentException("Invalid save namespace");
        }
        static string Hash(byte[] bytes)
        { using (var sha = SHA256.Create()) return BitConverter.ToString(sha.ComputeHash(bytes)).Replace("-", "").ToLowerInvariant(); }
        string Decode(string file)
        {
            if (new FileInfo(file).Length > (long)maxBytes + 128) throw new InvalidDataException("Save exceeds budget");
            var text = File.ReadAllText(file, new UTF8Encoding(false, true));
            var parts = text.Split(new[] { '\n' }, 3);
            if (parts[0].StartsWith("grea-save:", StringComparison.Ordinal) && parts[0] != "grea-save:1")
                throw new NotSupportedException("Unknown save version; original preserved");
            if (parts.Length != 3 || parts[0] != "grea-save:1" || parts[1] != Hash(Encoding.UTF8.GetBytes(parts[2])))
                throw new InvalidDataException("Save version or checksum mismatch; original preserved");
            return parts[2];
        }
        static bool Exists(string file)
        {
            try { File.GetAttributes(file); return true; }
            catch (FileNotFoundException) { return false; }
            catch (DirectoryNotFoundException) { return false; }
            // Access failures must not become an empty/new save.
        }
        public string Read()
        {
            if (Exists(path)) return Decode(path);
            if (Exists(path + ".pending") || Exists(path + ".backup"))
                throw new InvalidDataException("Main save is missing; explicit recovery is required");
            return null;
        }
        // Recovery is explicit and read-only; never silently overwrite a damaged save.
        public string ReadBackup() => Exists(path + ".backup") ? Decode(path + ".backup") : null;
        bool Valid(string file)
        {
            if (!Exists(file)) return false;
            try { Decode(file); return true; }
            catch (InvalidDataException) { return false; }
            catch (DecoderFallbackException) { return false; }
        }
#if UNITY_WEBGL && !UNITY_EDITOR
        // Web files live in memory until the browser has copied them to its database. FileStream.Flush(true) must not
        // be used for that: Unity 6000.7 suspends the calling code until the copy is made and lets the next frame run
        // meanwhile, which overwrites the suspended code's stack. Ask for a copy after this frame instead.
        [System.Runtime.InteropServices.DllImport("__Internal")] static extern void GreaPersistFiles();
        static void Flush(FileStream stream) => stream.Flush();
        static void Persist() => GreaPersistFiles();
#else
        static void Flush(FileStream stream) => stream.Flush(true);
        static void Persist() { }
#endif
        static void Quarantine(string file)
        { File.Move(file, file + ".corrupt-" + Guid.NewGuid().ToString("N")); }
        // Explicit application decision; never invoked implicitly by Read/Write.
        // A checksum-valid pending write takes precedence over the previous main save.
        public string Recover()
        {
            try { return RecoverFiles(); }
            finally { Persist(); }
        }
        string RecoverFiles()
        {
            var pending = path + ".pending";
            var backup = path + ".backup";
            // Classify all copies before mutation. Unknown versions and I/O failures propagate.
            var hasMain = Exists(path);
            var hasPending = Exists(pending);
            var hasBackup = Exists(backup);
            var validMain = Valid(path);
            var validPending = Valid(pending);
            var validBackup = Valid(backup);
            if (Exists(pending))
            {
                if (validPending)
                {
                    if (Exists(path) && !Valid(path)) Quarantine(path);
                    if (Exists(path)) File.Replace(pending, path, path + ".backup");
                    else File.Move(pending, path);
                    return "pending-committed";
                }
                Quarantine(pending);
            }
            if (validMain) return "main-preserved";
            if (!hasMain && !hasPending && !hasBackup) return "empty";
            if (!validBackup) throw new InvalidDataException("No valid recovery copy; damaged copies preserved");
            File.Copy(backup, pending, false);
            Decode(pending);
            if (Exists(path)) Quarantine(path);
            File.Move(pending, path);
            return "backup-restored";
        }
        public void Write(string value)
        {
            if (value == null) throw new ArgumentNullException(nameof(value));
            var bytes = new UTF8Encoding(false, true).GetBytes(value);
            if (bytes.Length > maxBytes) throw new ArgumentException("Save exceeds budget");
            if (Exists(path)) Decode(path); // Corrupt/unknown originals require explicit recovery.
            else if (Exists(path + ".backup"))
                throw new InvalidDataException("Main save is missing; recover backup before writing");
            Directory.CreateDirectory(Path.GetDirectoryName(path));
            var temp = path + ".pending";
            // A previous interruption is surfaced, never deleted implicitly.
            using (var stream = new FileStream(temp, FileMode.CreateNew, FileAccess.Write, FileShare.None))
            {
                var envelope = Encoding.UTF8.GetBytes("grea-save:1\n" + Hash(bytes) + "\n" + value);
                stream.Write(envelope, 0, envelope.Length); Flush(stream);
            }
            Decode(temp);
            if (Exists(path)) File.Replace(temp, path, path + ".backup");
            else File.Move(temp, path);
            Persist();
        }
        // Exclusive across processes: a lock file beside the save, held open without sharing. Another holder is
        // waited for up to two seconds, then the IOException propagates rather than writing unlocked.
        public IDisposable Lock()
        {
            Directory.CreateDirectory(Path.GetDirectoryName(path));
            var waited = System.Diagnostics.Stopwatch.StartNew();
            while (true)
            {
                try { return new FileStream(path + ".lock", FileMode.OpenOrCreate, FileAccess.ReadWrite, FileShare.None); }
                catch (IOException)
                {
                    if (waited.ElapsedMilliseconds >= 2000) throw;
                    System.Threading.Thread.Sleep(10);
                }
            }
        }
    }
}
