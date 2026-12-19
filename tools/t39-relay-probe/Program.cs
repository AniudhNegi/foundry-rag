using Azure.Core;
using Azure.Identity;
using Microsoft.Azure.Relay;
using System.Buffers.Binary;
using System.Net;
using System.Net.Sockets;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;

// A synthetic T39 smoke only. No real artifact, registry or user-data access.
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
        using var timer = new CancellationTokenSource(bulk ? TimeSpan.FromMinutes(5) : OperationLimit);
        CancellationToken ct = timer.Token;
        try
        {
            if (args is ["self-test"] or ["self-test-bulk"])
            {
                await SelfTest(bulk, ct);
                Console.WriteLine(bulk ? $"local synthetic bulk digest verified ({BulkBytes} bytes)" : "local synthetic digest exchange verified");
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
