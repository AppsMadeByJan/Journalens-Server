"""Small shared helpers for building in-memory test photos with EXIF."""
import io

import piexif
from PIL import Image


def make_jpeg_bytes(
    *,
    size: tuple[int, int] = (400, 300),
    color: str = "red",
    date: str | None = None,
    lat: float | None = None,
    lon: float | None = None,
) -> bytes:
    img = Image.new("RGB", size, color=color)
    buf = io.BytesIO()

    kwargs = {}
    if date or lat is not None:
        exif_ifd = {}
        if date:
            exif_ifd[piexif.ExifIFD.DateTimeOriginal] = date

        gps_ifd = {}
        if lat is not None and lon is not None:
            def dms(value: float):
                deg = int(value)
                m_float = (value - deg) * 60
                minute = int(m_float)
                sec = round((m_float - minute) * 60 * 100)
                return ((deg, 1), (minute, 1), (sec, 100))

            gps_ifd = {
                piexif.GPSIFD.GPSLatitudeRef: "N" if lat >= 0 else "S",
                piexif.GPSIFD.GPSLatitude: dms(abs(lat)),
                piexif.GPSIFD.GPSLongitudeRef: "E" if lon >= 0 else "W",
                piexif.GPSIFD.GPSLongitude: dms(abs(lon)),
            }
        kwargs["exif"] = piexif.dump({"0th": {}, "Exif": exif_ifd, "GPS": gps_ifd, "1st": {}, "thumbnail": None})

    img.save(buf, format="JPEG", **kwargs)
    return buf.getvalue()
