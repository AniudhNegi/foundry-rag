using Azure.Core;
using Azure.Identity;
using Microsoft.Azure.Relay;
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
        using var timer = new CancellationTokenSource(OperationLimit);
        CancellationToken ct = timer.Token;
        try
        {
            if (args is ["self-test"])
            {
                await SelfTest(ct);
                Console.WriteLine("local synthetic digest exchange verified");
                return 0;
            }
            if (args is ["listen", var address, var clientId] && Guid.TryParse(clientId, out _))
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
                        await Receive(stream, ct);
                        await stream.CloseAsync(ct);
                    }
                }
                finally
                {
                    using var close = new CancellationTokenSource(TimeSpan.FromSeconds(10));
                    await listener.CloseAsync(close.Token);
                }
                Console.WriteLine("relay-synthetic-payload-verified");
                return 0;
            }
            if (args is ["send", var target])
            {
                var client = new HybridConnectionClient(RelayAddress(target), RelayToken(new AzureCliCredential(), ct));
                var stream = await client.CreateConnectionAsync().WaitAsync(ct);
                await using (stream)
                {
                    await Send(stream, ct);
                    await stream.CloseAsync(ct);
                }
                Console.WriteLine("relay-synthetic-ack-verified");
                return 0;
            }
            Console.Error.WriteLine("Expected self-test, listen, or send");
            return 2;
        }
        catch (Exception error)
        {
            // Do not log tokens, external paths, or transport exception messages.
            Console.Error.WriteLine("Relay smoke failed: " + error.GetType().Name);
            return 1;
        }
    }

    private static async Task SelfTest(CancellationToken ct)
    {
        var listener = new TcpListener(IPAddress.Loopback, 0);
        listener.Start(1);
        try
        {
            using var outgoing = new TcpClient();
            await outgoing.ConnectAsync(IPAddress.Loopback, ((IPEndPoint)listener.LocalEndpoint).Port, ct);
            using var inbound = await listener.AcceptTcpClientAsync(ct);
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
