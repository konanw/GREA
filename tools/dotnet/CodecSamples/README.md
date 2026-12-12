# CodecSamples

Program used by `grea server codec-samples`. The command generates the project around this file, copies the
recovered codec classes and their runtime unchanged, builds it with the local .NET 8 SDK and runs it with a sample
spec. Each sample is written by the recovered `pack` method; when `unpack` is recovered the bytes are read back and
packed again. Static methods (for example a transport cipher) can be called with literal arguments. The program never
substitutes recovered logic; a missing runtime method must be supplied by the caller as a reviewed stand-in file.
