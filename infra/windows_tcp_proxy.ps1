$ErrorActionPreference = 'Stop'
$client = [Net.Sockets.TcpClient]::new()

try {
    $connection = $client.ConnectAsync([Net.IPAddress]::Parse($targetAddress), 22)
    if (-not $connection.Wait(5000)) {
        throw "Истёк тайм-аут TCP-подключения к ${targetAddress}:22"
    }

    $stream = $client.GetStream()
    $fromSsh = [Console]::OpenStandardInput().CopyToAsync($stream)
    $toSsh = $stream.CopyToAsync([Console]::OpenStandardOutput())

    # При EOF от SSH закрываем отправку в сокет и продолжаем читать ответ VM.
    # При EOF от VM завершение процесса закрывает stdin, даже если SSH ещё его держит.
    $copies = [Threading.Tasks.Task[]]@($fromSsh, $toSsh)
    $first = [Threading.Tasks.Task]::WhenAny($copies).GetAwaiter().GetResult()
    [void]$first.GetAwaiter().GetResult()
    if ($first -eq $fromSsh -and -not $toSsh.IsCompleted) {
        $client.Client.Shutdown([Net.Sockets.SocketShutdown]::Send)
    }
    [void]$toSsh.GetAwaiter().GetResult()
} catch {
    [Console]::Error.WriteLine($_.Exception.GetBaseException().Message)
    exit 1
} finally {
    $client.Close()
}
