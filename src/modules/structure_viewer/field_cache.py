"""Bounded in-process reuse of immutable numerical inputs and computed arrays."""
from collections import OrderedDict
from hashlib import sha256
import atexit
from threading import RLock

from core.cancellation import checkpoint


def digest(path, progress=None):
    import os
    hasher = sha256()
    with open(path, "rb") as stream:
        size = max(1, os.fstat(stream.fileno()).st_size) if progress else 1
        while block := stream.read(1 << 20):
            checkpoint()
            hasher.update(block)
            if progress:
                progress(min(1., stream.tell()/size))
    return hasher.digest()


class FieldCache:
    def __init__(self, limit=192*1024**2):
        self.limit = limit
        self.bytes = 0
        self._items = OrderedDict()
        self._lock = RLock()

    def get(self, key):
        checkpoint()
        with self._lock:
            if key in self._items:
                self._items.move_to_end(key)
                return self._items[key][0]
        return None

    def put(self, key, value, size):
        checkpoint()
        cost = int(size) + 1024
        if cost > self.limit:
            return
        with self._lock:
            if key in self._items:
                self.bytes -= self._items.pop(key)[1]
            self._items[key] = (value,cost)
            self.bytes += cost
            while self.bytes > self.limit or len(self._items)>64:
                self.bytes -= self._items.popitem(last=False)[1][1]

    def clear(self):
        with self._lock:
            self._items.clear()
            self.bytes=0


cache = FieldCache()

def surface_key(request, quality, symbols, coords, mapping, source):
    """A display change is not a new calculation. Geometry and charge edits are."""
    import numpy as np
    from core import esp
    key = sha256(np.ascontiguousarray(coords, dtype="<f8").tobytes())
    # Keep the heavy orbital list out of the UI thread's text formatting.
    key.update(repr((tuple(symbols), quality, request.mode, request.frame, request.net,
                     request.molden, request.molden_stamp, request.density, request.field,
                     request.level, request.auto_level, request.formal, request.gpu)).encode())
    if request.mode == "molden":
        from core.gaussian_basis import choice_stamp
        key.update(repr(choice_stamp(request.molden)).encode())
        key.update(str(source or request.output).encode())
    if request.orbitals:
        key.update(np.asarray([(spin == "b", i, e, occ) for spin, i, e, occ in request.orbitals],
                              dtype="<f8").tobytes())
    if request.mode in esp.CHARGES:
        key.update(str(source).encode())
        entries = (mapping or {}).get(request.mode)
        if isinstance(entries, np.ndarray) and entries.dtype.kind in "ifu":
            key.update(np.ascontiguousarray(entries, dtype="<f8").tobytes())
        else:
            key.update(repr(entries).encode())
    return key.digest()


class SurfaceSession:
    """Keep completed maps until process exit, independent of the bounded field LRU.

    The map is the sampled surface and potential used in the viewport. Do not
    evaluate a huge 3D potential just to display it again. Native wavefunction
    handles and GL objects never enter a snapshot. TemporaryFile closes on exit.
    """
    def __init__(self):
        self._saved = {}
        self._lock = RLock()

    def has(self, key):
        with self._lock:
            return key in self._saved

    def store(self, key, result):
        import tempfile
        import numpy as np
        from dataclasses import replace
        if result.get("quantum") is not None:
            return
        arrays = {k: result[k] for k in ("vertices", "faces", "vertex_normals",
                  "esp_values", "weights", "point_charges", "coords")
                  if result.get(k) is not None}
        metadata = {k: result.get(k) for k in ("grid", "net", "request", "source", "step", "basis_key", "selection",
                    "revisions", "symbols", "role", "esp_source", "tool_version",
                    "real_density", "backend", "density_level", "center_source", "nuclei", "inner_cores")}
        field = result.get("field")
        if field is not None:
            metadata["field"] = replace(field, datasets=[])
            arrays["volume"] = field.datasets[0]
        metadata["fingerprints"] = tuple(digest(path) for path, *_ in result["revisions"])
        calc = result.get("molden_calc")
        if calc and metadata["fingerprints"] != calc.fingerprints:
            return
        checkpoint()
        storage = tempfile.TemporaryFile(prefix="OrcaView-ESP-")
        try:
            np.savez(storage, **arrays)
            storage.flush()
            checkpoint()
        except BaseException:
            storage.close()
            raise
        with self._lock:
            old = self._saved.get(key)
            self._saved[key] = (metadata, storage, RLock())
        if old is not None:
            self._close(old)

    @staticmethod
    def _close(entry):
        _, storage, lock = entry
        with lock:
            storage.close()

    def _discard(self, key, entry):
        # A newer worker may already have replaced this key.
        with self._lock:
            if self._saved.get(key) is not entry:
                return
            del self._saved[key]
        self._close(entry)

    def restore(self, key):
        import numpy as np
        from dataclasses import replace
        from .esp_field import stamp
        with self._lock:
            entry = self._saved.get(key)
        if not entry:
            return None
        metadata, storage, lock = entry
        try:
            if metadata.get("selection"):
                from core.gaussian_basis import choice_stamp
                if metadata["selection"] != choice_stamp(metadata["source"]):
                    self._discard(key, entry)
                    return None
            for rev, fingerprint in zip(metadata["revisions"], metadata["fingerprints"]):
                if stamp(rev[0]) != rev or digest(rev[0]) != fingerprint or stamp(rev[0]) != rev:
                    self._discard(key, entry)
                    return None
            checkpoint()
            with lock:
                storage.seek(0)
                with np.load(storage, allow_pickle=False) as archive:
                    arrays = {k: archive[k] for k in archive.files}
            checkpoint()
        except (OSError, ValueError, EOFError):
            self._discard(key, entry)
            return None
        info = dict(metadata)
        field = info.get("field")
        if field is not None:
            field = replace(field, datasets=[arrays.pop("volume")])
        info.update(field=field, cube_path=None, quantum=None, point_charges=None, scale_cache={})
        info.update(arrays)
        info["vert_normals"] = info["vertex_normals"]
        info["normals"] = info["vertex_normals"][info["faces"]].reshape(-1, 3)
        return info

    def clear(self):
        with self._lock:
            entries = list(self._saved.values())
            self._saved.clear()
        for entry in entries:
            self._close(entry)


session = SurfaceSession()
atexit.register(session.clear)
