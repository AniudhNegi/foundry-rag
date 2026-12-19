using Azure.Core;
using Azure.Identity;
using Microsoft.Azure.Relay;
using System.Buffers.Binary;
using System.Net;
using System.Net.Sockets;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;

// Dummy probes remain separate from the explicit, receipt-pinned release transfer.
static class RelayProbe
{
    private static readonly byte[] Payload = Encoding.ASCII.GetBytes("foundry-t39-relay-synthetic-v1");
    private static readonly byte[] Proof = SHA256.HashData(Payload);
    private static readonly TimeSpan OperationLimit = TimeSpan.FromMinutes(3);

    private static async Task Receive(Stream stream, CancellationToken ct)
    {
        var received = new byte[Payload.Length];
        await stream.ReadExactlyAsync(received, ct);
        if (!received.SequenceEqual(Payload))
            throw new InvalidOperationException("Unexpected synthetic payload");
        await stream.WriteAsync(Proof, ct);
        await stream.FlushAsync(ct);
    }

    private static async Task Send(Stream stream, CancellationToken ct)
    {
        await stream.WriteAsync(Payload, ct);
        await stream.FlushAsync(ct);
        var returned = new byte[Proof.Length];
        await stream.ReadExactlyAsync(returned, ct);
        if (!returned.SequenceEqual(Proof))
            throw new InvalidOperationException("Digest acknowledgment mismatch");
    }

    // Exactly the approved dummy volume. No file reads and no caller-selected payload or length.
    private const int BulkBytes = 331_663_872;
    private const int BulkBlock = 32 * 1024;

    private static byte[] NewBulkBlock()
    {
        var block = new byte[BulkBlock];
        uint state = 39919;
        for (int i = 0; i < block.Length; i++)
        {
            state ^= state << 13;
            state ^= state >> 17;
            state ^= state << 5;
            block[i] = (byte)state;
        }
        return block;
    }

    private static async Task ExchangeBulk(Stream stream, bool receive, CancellationToken ct)
    {
        var expected = NewBulkBlock();
        var actual = new byte[BulkBlock];
        using var digest = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        for (int offset = 0; offset < BulkBytes; offset += BulkBlock)
        {
            BinaryPrimitives.WriteInt32BigEndian(expected, offset);
            int length = Math.Min(BulkBlock, BulkBytes - offset);
            if (receive)
            {
                await stream.ReadExactlyAsync(actual.AsMemory(0, length), ct);
                if (!actual.AsSpan(0, length).SequenceEqual(expected.AsSpan(0, length)))
                    throw new InvalidDataException("Unexpected bulk probe bytes");
                digest.AppendData(actual, 0, length);
            }
            else
            {
                await stream.WriteAsync(expected.AsMemory(0, length), ct);
                digest.AppendData(expected, 0, length);
            }
        }

        byte[] proof = digest.GetHashAndReset();
        if (receive)
        {
            await stream.WriteAsync(proof, ct);
            await stream.FlushAsync(ct);
        }
        else
        {
            await stream.FlushAsync(ct);
            var ack = new byte[proof.Length];
            await stream.ReadExactlyAsync(ack, ct);
            if (!ack.SequenceEqual(proof))
                throw new InvalidDataException("Bulk digest acknowledgment mismatch");
        }
    }

    private static Uri RelayAddress(string address)
    {
        if (!Regex.IsMatch(address,
            @"\Asb://[a-z][a-z0-9-]{4,49}\.servicebus\.windows\.net/[a-z][a-z0-9-]{0,39}\z",
            RegexOptions.CultureInvariant,
            TimeSpan.FromMilliseconds(100)))
            throw new ArgumentException("Expected a single Azure Relay hybrid connection address");
        return new Uri(address);
    }

    private static TokenProvider RelayToken(TokenCredential credential, CancellationToken ct) =>
        TokenProvider.CreateAzureActiveDirectoryTokenProvider(
            async (audience, _, _) =>
            {
                if (!StringComparer.Ordinal.Equals(audience.TrimEnd('/'), "https://relay.azure.net"))
                    throw new InvalidOperationException("Unexpected Relay token audience");
                AccessToken token = await credential.GetTokenAsync(
                    new TokenRequestContext(["https://relay.azure.net/.default"]), ct);
                return token.Token;
            }, "https://login.microsoftonline.com/organizations");

    public static async Task<int> Main(string[] args)
    {
        bool bulk = args is ["self-test-bulk"] ||
            (args.Length > 0 && args[0] is "listen-bulk" or "send-bulk");
        bool release = args.Length > 0 && args[0] is "listen-release" or "send-release" or "self-test-release";
        using var timer = new CancellationTokenSource(release ? TimeSpan.FromMinutes(8)
            : bulk ? TimeSpan.FromMinutes(5) : OperationLimit);
        CancellationToken ct = timer.Token;
        try
        {
            if (args is ["self-test"] or ["self-test-bulk"])
            {
                await SelfTest(bulk, ct);
                Console.WriteLine(bulk ? $"local synthetic bulk digest verified ({BulkBytes} bytes)" : "local synthetic digest exchange verified");
                return 0;
            }
            if (args is ["self-test-release"])
            {
                await SelfTestRelease(ct);
                Console.WriteLine("local release Relay framing, integrity and rejection verified");
                return 0;
            }
            if (args is ["listen-release", var releaseAddress, var listenerId,
                         var releaseLength, var releaseHash, var destination]
                && Guid.TryParse(listenerId, out _))
            {
                var pin = ReleaseStream.Pin(releaseLength, releaseHash);
                var listener = new HybridConnectionListener(RelayAddress(releaseAddress),
                    RelayToken(new ManagedIdentityCredential(ManagedIdentityId.FromUserAssignedClientId(listenerId)), ct));
                await listener.OpenAsync(ct);
                Console.WriteLine("relay-release-listener-ready");
                try
                {
                    await using var stream = await listener.AcceptConnectionAsync().WaitAsync(ct)
                        ?? throw new InvalidOperationException("No release stream");
                    await ReleaseStream.Receive(stream, destination, pin.Length, pin.Digest, ct);
                    await stream.CloseAsync(ct);
                }
                finally
                {
                    using var close = new CancellationTokenSource(TimeSpan.FromSeconds(10));
                    await listener.CloseAsync(close.Token);
                }
                Console.WriteLine($"relay-release-transport-verified bytes={pin.Length}");
                return 0;
            }
            if (args is ["send-release", var releaseTarget, var sendLength, var sendHash, var source])
            {
                var pin = ReleaseStream.Pin(sendLength, sendHash);
                using var input = File.OpenRead(source);
                if (input.Length != pin.Length)
                    throw new InvalidDataException("Release input has unexpected length");
                var client = new HybridConnectionClient(RelayAddress(releaseTarget), RelayToken(new AzureCliCredential(), ct));
                await using var stream = await client.CreateConnectionAsync().WaitAsync(ct);
                await ReleaseStream.Send(stream, input, pin.Length, pin.Digest, ct);
                await stream.CloseAsync(ct);
                Console.WriteLine($"relay-release-transport-ack-verified bytes={pin.Length}");
                return 0;
            }
            if (args is [("listen" or "listen-bulk"), var address, var clientId] && Guid.TryParse(clientId, out _))
            {
                var listener = new HybridConnectionListener(RelayAddress(address),
                    RelayToken(new ManagedIdentityCredential(ManagedIdentityId.FromUserAssignedClientId(clientId)), ct));
                await listener.OpenAsync(ct);
                Console.WriteLine("relay-listener-ready");
                try
                {
                    var stream = await listener.AcceptConnectionAsync().WaitAsync(ct)
                        ?? throw new InvalidOperationException("No relay stream");
                    await using (stream)
                    {
                        if (bulk) await ExchangeBulk(stream, receive: true, ct);
                        else await Receive(stream, ct);
                        await stream.CloseAsync(ct);
                    }
                }
                finally
                {
                    using var close = new CancellationTokenSource(TimeSpan.FromSeconds(10));
                    await listener.CloseAsync(close.Token);
                }
                Console.WriteLine(bulk ? $"relay-synthetic-bulk-received bytes={BulkBytes}" : "relay-synthetic-payload-verified");
                return 0;
            }
            if (args is [("send" or "send-bulk"), var target])
            {
                var client = new HybridConnectionClient(RelayAddress(target), RelayToken(new AzureCliCredential(), ct));
                var stream = await client.CreateConnectionAsync().WaitAsync(ct);
                await using (stream)
                {
                    if (bulk) await ExchangeBulk(stream, receive: false, ct);
                    else await Send(stream, ct);
                    await stream.CloseAsync(ct);
                }
                Console.WriteLine(bulk ? $"relay-synthetic-bulk-ack-verified bytes={BulkBytes}" : "relay-synthetic-ack-verified");
                return 0;
            }
            Console.Error.WriteLine("Expected self-test, listen, or send, with optional -bulk suffix");
            return 2;
        }
        catch (Exception error)
        {
            // Do not log tokens, external paths, or transport exception messages.
            Console.Error.WriteLine("Relay smoke failed: " + error.GetType().Name);
            return 1;
        }
    }

    private static async Task SelfTestRelease(CancellationToken ct)
    {
        var tmp = Directory.CreateTempSubdirectory("release-fixture-");
        try
        {
            var payload = Enumerable.Range(0, 150_025).Select(i => (byte)i).ToArray();
            var digest = SHA256.HashData(payload);
            var destination = Path.Combine(tmp.FullName, "release.bin");
            var listener = new TcpListener(IPAddress.Loopback, 0);
            listener.Start(1);
            try
            {
                using var sender = new TcpClient();
                await sender.ConnectAsync(IPAddress.Loopback, ((IPEndPoint)listener.LocalEndpoint).Port, ct);
                using var receiver = await listener.AcceptTcpClientAsync(ct);
                using var source = new MemoryStream(payload);
                await Task.WhenAll(
                    ReleaseStream.Receive(receiver.GetStream(), destination, payload.Length, digest, ct),
                    ReleaseStream.Send(sender.GetStream(), source, payload.Length, digest, ct));
                if (!(await File.ReadAllBytesAsync(destination, ct)).SequenceEqual(payload))
                    throw new InvalidDataException("Local release copy mismatch");
            }
            finally { listener.Stop(); }
            foreach (byte[] invalid in new[] { payload[..10], payload.Concat(new byte[] { 1 }).ToArray() })
            {
                var absent = Path.Combine(tmp.FullName, "must-not-exist");
                try
                {
                    await ReleaseStream.Receive(new MemoryStream(invalid), absent, payload.Length, digest, ct);
                    throw new InvalidOperationException("Accepted invalid transfer");
                }
                catch (Exception error) when (error is EndOfStreamException or InvalidDataException)
                {
                    if (File.Exists(absent) || File.Exists(absent + ".partial"))
                        throw new InvalidOperationException("Failed transfer left output");
                }
            }
        }
        finally { tmp.Delete(recursive: true); }
    }

    private static async Task SelfTest(bool bulk, CancellationToken ct)
    {
        var listener = new TcpListener(IPAddress.Loopback, 0);
        listener.Start(1);
        try
        {
            using var outgoing = new TcpClient();
            await outgoing.ConnectAsync(IPAddress.Loopback, ((IPEndPoint)listener.LocalEndpoint).Port, ct);
            using var inbound = await listener.AcceptTcpClientAsync(ct);
            if (bulk)
            {
                await Task.WhenAll(ExchangeBulk(inbound.GetStream(), receive: true, ct),
                    ExchangeBulk(outgoing.GetStream(), receive: false, ct));
                using var truncated = new MemoryStream(NewBulkBlock()[..12]);
                try
                {
                    await ExchangeBulk(truncated, receive: true, ct);
                }
                catch (EndOfStreamException)
                {
                    using var corrupted = new MemoryStream(new byte[BulkBlock]);
                    try
                    {
                        await ExchangeBulk(corrupted, receive: true, ct);
                    }
                    catch (InvalidDataException) { return; }
                    throw new InvalidOperationException("Corrupted dummy bytes accepted");
                }
                throw new InvalidOperationException("Truncated dummy bytes accepted");
            }
            await Task.WhenAll(Receive(inbound.GetStream(), ct), Send(outgoing.GetStream(), ct));
            using var bad = new MemoryStream(new byte[Payload.Length]);
            try
            {
                await Receive(bad, ct);
            }
            catch (InvalidOperationException)
            {
                return;
            }
            throw new InvalidOperationException("Bad synthetic payload accepted");
        }
        finally
        {
            listener.Stop();
        }
    }
}

// The caller supplies the independently approved byte count and digest on both
// sides. Neither the remote peer nor any data on the stream picks a local path.
static class ReleaseStream
{
    private const int BlockSize = 32 * 1024;
    private const long MaxBytes = 512L * 1024 * 1024;

    internal static (long Length, byte[] Digest) Pin(string length, string digest)
    {
        if (!long.TryParse(length, System.Globalization.NumberStyles.None,
                           System.Globalization.CultureInfo.InvariantCulture, out long n)
            || n <= 0 || n > MaxBytes || digest.Length != 64
            || digest.Any(c => !(c is >= '0' and <= '9' or >= 'a' and <= 'f')))
            throw new InvalidDataException("Invalid approved transfer pin");
        return (n, Convert.FromHexString(digest));
    }

    private static async Task Copy(Stream from, Stream to, long length, byte[] expected,
                                   CancellationToken ct)
    {
        var buffer = new byte[BlockSize];
        using var hash = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        for (long remaining = length; remaining > 0;)
        {
            int count = (int)Math.Min(buffer.Length, remaining);
            await from.ReadExactlyAsync(buffer.AsMemory(0, count), ct);
            hash.AppendData(buffer, 0, count);
            await to.WriteAsync(buffer.AsMemory(0, count), ct);
            remaining -= count;
        }
        if (!CryptographicOperations.FixedTimeEquals(hash.GetHashAndReset(), expected))
            throw new InvalidDataException("Release stream hash mismatch");
    }

    internal static async Task Send(Stream wire, Stream input, long length, byte[] digest,
                                    CancellationToken ct)
    {
        await Copy(input, wire, length, digest, ct);
        var marker = new byte[1];
        if (await input.ReadAsync(marker, ct) != 0)
            throw new InvalidDataException("Release input longer than approved");
        await wire.WriteAsync(marker, ct);
        await wire.FlushAsync(ct);
        var ack = new byte[digest.Length];
        await wire.ReadExactlyAsync(ack, ct);
        if (!CryptographicOperations.FixedTimeEquals(ack, digest))
            throw new InvalidDataException("Release ack mismatch");
    }

    // Keep incomplete bytes private and unlink them on every failure. Complete
    // only renames inside the approved destination's own private directory.
    internal static async Task Receive(Stream wire, string destination, long length, byte[] digest,
                                       CancellationToken ct)
    {
        string partial = destination + ".partial";
        var options = new FileStreamOptions {
            Access = FileAccess.Write,
            Mode = FileMode.CreateNew,
            Options = FileOptions.Asynchronous
        };
        if (!OperatingSystem.IsWindows())
            options.UnixCreateMode = UnixFileMode.UserRead | UnixFileMode.UserWrite;
        else
            throw new PlatformNotSupportedException("Release receive requires Unix file permissions");
        using var output = new FileStream(partial, options);
        bool completed = false;
        try
        {
            await Copy(wire, output, length, digest, ct);
            var marker = new byte[1];
            await wire.ReadExactlyAsync(marker, ct);
            if (marker[0] != 0)
                throw new InvalidDataException("Release termination mismatch");
            await output.FlushAsync(ct);
            await output.DisposeAsync();
            File.Move(partial, destination, overwrite: false);
            completed = true;
            await wire.WriteAsync(digest, ct);
            await wire.FlushAsync(ct);
        }
        finally
        {
            if (!completed)
            {
                output.Dispose();
                File.Delete(partial);
            }
        }
    }
}
