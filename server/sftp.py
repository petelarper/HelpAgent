"""A small SFTP (version 3) client over an already signed-in SSH connection."""
import struct, subprocess


def u32(n):
    return struct.pack(">I", n)


def string(b):
    b = b.encode() if isinstance(b, str) else b
    return u32(len(b)) + b


class Reader:
    def __init__(self, data):
        self.data, self.at = data, 0

    def take(self, n):
        out = self.data[self.at:self.at + n]
        self.at += n
        return out

    def u32(self):
        return struct.unpack(">I", self.take(4))[0]

    def u64(self):
        return struct.unpack(">Q", self.take(8))[0]

    def string(self):
        return self.take(self.u32())

    def attrs(self):
        flags, out = self.u32(), {}
        if flags & 1:
            out["size"] = self.u64()
        if flags & 2:
            self.take(8)
        if flags & 4:
            out["dir"] = self.u32() & 0o170000 == 0o040000
        if flags & 8:
            self.u32()
            out["changed"] = self.u32()
        if flags & 0x80000000:
            for _ in range(self.u32() * 2):
                self.string()
        return out


class SFTP:
    def __init__(self, ssh_command):
        self.proc = subprocess.Popen(ssh_command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL)
        self.send(1, u32(3))
        self.receive()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.proc.kill()
        self.proc.wait()
        for pipe in (self.proc.stdin, self.proc.stdout):
            try:
                pipe.close()
            except OSError:
                pass

    def send(self, kind, payload):
        self.proc.stdin.write(u32(len(payload) + 1) + bytes([kind]) + payload)
        self.proc.stdin.flush()

    def receive(self):
        head = self.proc.stdout.read(4)
        size = struct.unpack(">I", head)[0] if len(head) == 4 else 0
        if not 0 < size <= 1 << 20:
            raise ValueError("Lost the connection to the computer.")
        data = self.proc.stdout.read(size)
        if len(data) != size:
            raise ValueError("Lost the connection to the computer.")
        return data[0], Reader(data[1:])

    def request(self, kind, payload, end_ok=False):
        self.send(kind, u32(1) + payload)
        got, r = self.receive()
        r.u32()
        if got == 101:  # status
            code = r.u32()
            if code == 1 and end_ok:
                return None
            if code:
                raise ValueError({2: "No such file or folder.", 3: "The computer refused: permission denied."}.get(
                    code, "The computer could not do that."))
        return r

    def realpath(self, path):
        r = self.request(16, string(path))
        r.u32()
        return r.string().decode("utf-8", "replace")

    def listdir(self, path):
        handle = self.request(11, string(path)).string()
        out = []
        while len(out) < 5000:
            r = self.request(12, string(handle), end_ok=True)
            if r is None:
                break
            for _ in range(r.u32()):
                name = r.string().decode("utf-8", "replace")
                r.string()
                info = r.attrs()
                if name not in (".", ".."):
                    out.append(dict(info, name=name))
        self.request(4, string(handle))
        return sorted(out, key=lambda f: (not f.get("dir"), f["name"].lower()))

    def read(self, path):
        """Yields the file in pieces."""
        handle = self.request(3, string(path) + u32(1) + u32(0)).string()
        offset = 0
        while True:
            r = self.request(5, string(handle) + struct.pack(">QI", offset, 32768), end_ok=True)
            if r is None:
                break
            chunk = r.string()
            offset += len(chunk)
            yield chunk
        self.request(4, string(handle))

    def write(self, path, source, length):
        handle = self.request(3, string(path) + u32(2 | 8 | 16) + u32(0)).string()
        offset = 0
        while offset < length:
            chunk = source.read(min(32768, length - offset))
            if not chunk:
                raise ValueError("The upload stopped early.")
            self.request(6, string(handle) + struct.pack(">Q", offset) + string(chunk))
            offset += len(chunk)
        self.request(4, string(handle))

    def remove(self, path):
        self.request(13, string(path))

    def mkdir(self, path):
        self.request(14, string(path) + u32(0))

    def rmdir(self, path):
        self.request(15, string(path))

    def rename(self, path, to):
        self.request(18, string(path) + string(to))
