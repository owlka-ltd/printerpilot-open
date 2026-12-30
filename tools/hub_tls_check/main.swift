import Foundation

let args = CommandLine.arguments
let plain = URL(string: "http://127.0.0.1:\(args[1])")!, routing = args[2], otherPort = Int(args[3])!
var failures = 0
func expect(_ ok: Bool, _ what: String) { print(ok ? "ok    " : "WRONG ", what); if !ok { failures += 1 } }

func get(_ url: URL, _ session: URLSession) async -> Error? {
    do { _ = try await session.data(for: URLRequest(url: url, timeoutInterval: 5)); return nil } catch { return error }
}
func code(_ e: Error?) -> Int { (e as NSError?)?.code ?? 0 }

// The exception really is in force in this process, so what follows is allowed by it and not by its absence.
expect(code(await get(URL(string: "http://192.0.2.1/")!, .shared)) == -1022, "a public address is refused in the clear by App Transport Security")

let tls = HubTLS(store: MemorySecretStore())
let reach = await tls.check(plain, expecting: routing)
expect(reach == .secure, "the phone moves to the encrypted door (\(reach))")
let door = tls.secured(plain)
expect(door.scheme == "https", "and uses it from then on (\(door))")
let ask = door.appendingPathComponent("v1/lan/identity")
expect(await get(ask, tls.session) == nil, "its certificate is accepted")
expect(await get(ask, .shared) != nil, "a session without the check does not accept it, so the check is what does")

let impostor = HubTLS(store: MemorySecretStore())
impostor.remember(HubDoor(routing: routing, port: otherPort, sha256: tls.door(for: plain)!.sha256), for: plain)
let refused = await get(URL(string: "https://127.0.0.1:\(otherPort)/v1/lan/identity")!, impostor.session)
expect(code(refused) == NSURLErrorCancelled, "a different certificate at a known door is refused (\(code(refused)))")
expect(await get(URL(string: "https://127.0.0.1:\(otherPort)/")!, tls.session) != nil, "an unknown self-signed server is refused by the system's rules")

let t = Date()
for _ in 0..<50 { _ = await get(ask, tls.session) }
print(String(format: "      50 requests one after another: %.1f ms each", Date().timeIntervalSince(t) * 20))
exit(failures == 0 ? 0 : 1)
