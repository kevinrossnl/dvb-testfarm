# Services that can go away

A test can start network storage, a SAT>IP server, a stream server or a package
source, and let it go away at any moment. Each service is a container, made for
one test and removed after it. You need Docker, as for [the pc](pc.md).

```python
@pytest.mark.dut("satip-client", impact="safe")
def test_server_that_goes_away(dut, services):
    server = services.start("satip", beside=dut)
    assert dut.tune()["end"] == "lock"

    server.vanish("silent")
    assert dut.tune()["end"] == "timed out"
```

| Service | What it is | Address | Options |
|---|---|---|---|
| `smb` | Samba, SMB 2 and 3, share `media`, no password | `smb://HOST:PORT/media` | `read_only` |
| `nfs` | NFS 4, export `/media` | `nfs://HOST:PORT/media` | |
| `satip` | SAT>IP server with one transponder | `rtsp://HOST:PORT` | `lock_delay`, `frequencies`, `level`, `quality` |
| `stream` | Web server: `/NAME` is a file in which a player can seek, `/live/NAME` a stream without end | `http://HOST:PORT` | |
| `https` | Web server with https, [under the names of real sites](#https-under-a-real-name) | `https://SITE` | |
| `packages` | The same web server, for packages | `http://HOST:PORT` | |

`services.start(name, files=None, beside=None, **options)` returns when the
service answers. `files` is what it offers, as `{name: bytes or path}`. Without
it that is [`test.ts`](../media/README.md). The first use builds an image, which
takes a minute or so.

The service has `host`, `port` and `url`. `log()` returns what its program wrote,
such as every request.

Something else, such as a camera? [Add a service of your own](your-place.md#a-service), from a
folder with a `Dockerfile`.

## Going away and coming back

| Call | What happens |
|---|---|
| `vanish()` or `vanish("refused")` | The program ends. Open connections are closed, new ones are refused |
| `vanish("silent")` | Nothing answers any more. Connections stay open, and new ones seem to work but get no answer |
| `come_back()` | It is there again, at the same address |
| `with service.away("silent"):` | Away during this block |

All of them return when it has happened, so you do not have to wait.

`silent` is what a program notices when a server hangs. When a cable is pulled,
new connections are not even accepted. That difference is not made here.

If a service ends by itself, the test has no result.

## https, under a real name

A plugin often has a fixed address in it, with https. This plays the part of that site:

```python
@pytest.mark.dut("enigma2.python", impact="reversible")
def test_server_that_is_busy(dut, services):
    sites = services.start(
        "https",
        files={"raw.example.com/lists/all.xml": b"<list/>", "api.example.org/version": b"2"},
        beside=dut,
    )
    sites.fail("raw.example.com/lists/all.xml", 429, times=2)
    ...  # the plugin gets https://raw.example.com/lists/all.xml, at the third attempt
```

The names of the files are the addresses, without `https://`. One service can be several
sites. The device gets their names in `/etc/hosts`, and a certificate made for this test
among those it trusts. Both are gone with its container. Nothing changes on your
computer, and the real sites are never asked.

| Call | From now on |
|---|---|
| `fail(address)` or `fail(address, "cut off")` | Half of the file comes, then the connection is closed |
| `fail(address, "silent")` | Half of the file comes, then nothing any more, and the connection stays open |
| `fail(address, 500)` | This status, from 400 to 599. With 429 (too many requests) and 503 comes `Retry-After: 1` |
| `fail(address, ..., times=2)` | Only for the first two requests |
| `repair(address)`, `repair()` | This address works again, or all of them |

An address also stands for everything below it: `fail("raw.example.com", 500)` is the
whole site. The other addresses go on. To let all sites go away, use `vanish()`, as for
every service. `log()` has every request with its status, so you can count attempts.

- Only for a device in a container, on the pc or in an image. A real receiver would have
  to trust the certificate as well; the test is skipped there.
- Programs that use the certificates of the system see it: Python, Twisted, curl, and
  `requests`. A program that read them before this service started needs
  `dut.restart()`. A plugin with a list of its own does not see it.
- The certificate is valid from now on. With a clock that was set back, it is not.

## Who can reach it

- `beside=dut`, and the device runs in a container: only that container. They
  share one network, which may have no way out. The address is `127.0.0.1`.
- Otherwise: only this computer, at `127.0.0.1` and a free port.
  If pytest itself runs in a container, as in a round on Forgejo, it is not that computer and
  cannot reach the service: use `beside=dut` there.
- A real receiver: start pytest with `--services-address` and the address of this
  computer in your network. Without it the test is skipped. **Everybody who can
  reach that address can then use the service, without a password.** Docker on
  Windows or in WSL may need more than this. This has not been tried yet with a
  receiver.

No service gets extra rights on your computer or loads a kernel module.

## Good to know

- `nfs` keeps its files in memory, because an NFS server that uses the disk needs
  the kernel or far-reaching rights. A file is at most 2 MB, there are no folders,
  and after `vanish()` and `come_back()` it starts again with the files of the
  test. After `silent` everything is still there. Use `smb` for large files. NFS 3
  is not offered.
- `satip` does not announce itself on the network; give the client its address.
  It has a lock `lock_delay` seconds after tuning. With `frequencies=[11494]` only
  that frequency has a signal. From outside its container it can only send inside
  the RTSP connection (`RTP/AVP/TCP`), because Docker does not pass UDP back.
- `/live/NAME` and `satip` repeat the file without a gap in the times. That needs
  a transport stream with one service, that ends with a whole picture.
- Packages are made in the test itself:

  ```python
  from dvb_testfarm.services.packages import Package, feed

  example = Package("enigma2-example", "1.0", {"/usr/share/example": b"text"})
  source = services.start("packages", files=feed(example), beside=dut)
  ```

  An `.ipk` file that you have already goes in by its path: `feed(example, "out/example.ipk")`.
  The receiver needs `src/gz NAME URL` in the settings of opkg.

## satip-client on the pc

The kind of place `satip-client` runs the program of oe-alliance that turns a
SAT>IP server into a tuner, at any commit (`satip-client.commit=f54c2d0`). A
small library pretends to be the driver of the virtual tuner. There is no
enigma2 and no picture; you see what the program says to the driver.

```yaml
devices:
  client:
    kind: satip-client
```

| Call | Does |
|---|---|
| `dut.tune(frequency, asks_settings=True, seconds=10)` | Tunes, and returns `end` (`lock`, `timed out` or `no answer yet`), `after` in seconds and `received` in bytes. Some drivers do not ask for the settings first; imitate those with `asks_settings=False` |
| `dut.listen(seconds)` | Returns how many bytes of the stream reach the tuner |

## Cleaning up

The images stay. List them with `docker images dvb-testfarm-services` and
`docker images dvb-testfarm-satip-client`. `--services-name` and the setting
`name` change these names.
