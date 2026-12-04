"""Tách form tạo phiên (multipart hoặc urlencoded) hoàn toàn trong RAM, không tạo file tạm.

Không dùng `Form`/`UploadFile` của FastAPI vì chúng đệm file lớn ra đĩa (`SpooledTemporaryFile`).
Ở đây body đã nằm trong RAM (middleware giới hạn kích thước), parser streaming của
`python-multipart` chỉ ghi vào `bytearray`. File CV không bao giờ chạm đĩa.
"""

from dataclasses import dataclass, field
from typing import Final
from urllib.parse import parse_qsl

from python_multipart.exceptions import FormParserError
from python_multipart.multipart import MultipartParser, parse_options_header

from src.core.errors import InputValidationError, PayloadTooLargeError

_FORM_CODE: Final = "multipart_invalid"
_MAX_BOUNDARY_BYTES: Final = 70
_MULTIPART_TYPE: Final = b"multipart/form-data"
_URLENCODED_TYPE: Final = "application/x-www-form-urlencoded"
_INVALID_MESSAGE: Final = "Dữ liệu biểu mẫu gửi lên không hợp lệ."
_TOO_LARGE_MESSAGE: Final = "Một trường trong biểu mẫu quá lớn."
_FILE_TOO_LARGE_MESSAGE: Final = "Tệp đính kèm quá lớn."


@dataclass(frozen=True)
class ParsedForm:
    """Kết quả tách form: trường văn bản, bytes của file (nếu có), content type và tên file.

    Tên file do client tự khai: chỉ dùng để gợi ý thông báo lỗi, không được log hay lưu.
    """

    fields: dict[str, str]
    file: bytes | None
    file_content_type: str | None
    file_name: str | None = None


def _invalid() -> InputValidationError:
    """Lỗi chung, không nhắc tên trường hay nội dung đã gửi."""
    return InputValidationError(_INVALID_MESSAGE, code=_FORM_CODE)


@dataclass
class _Collector:
    """Gom các phần của multipart qua callback của parser (chỉ ghi vào bộ nhớ)."""

    text_fields: frozenset[str]
    file_field: str
    max_field_bytes: int
    max_file_bytes: int
    max_parts: int
    fields: dict[str, str] = field(default_factory=dict)
    file: bytes | None = None
    file_content_type: str | None = None
    file_name: str | None = None
    ended: bool = False
    _parts: int = 0
    _header_name: bytearray = field(default_factory=bytearray)
    _header_value: bytearray = field(default_factory=bytearray)
    _headers: dict[bytes, bytes] = field(default_factory=dict)
    _name: str | None = None
    _is_file: bool = False
    _buffer: bytearray = field(default_factory=bytearray)
    _limit: int = 0

    def on_part_begin(self) -> None:
        """Bắt đầu một phần mới; vượt số phần cho phép thì từ chối."""
        self._parts += 1
        if self._parts > self.max_parts:
            raise _invalid()
        self._headers = {}
        self._header_name = bytearray()
        self._header_value = bytearray()
        self._name = None
        self._buffer = bytearray()

    def on_header_field(self, data: bytes, start: int, end: int) -> None:
        """Nối tên header."""
        self._header_name += data[start:end]

    def on_header_value(self, data: bytes, start: int, end: int) -> None:
        """Nối giá trị header."""
        self._header_value += data[start:end]

    def on_header_end(self) -> None:
        """Kết thúc một header."""
        self._headers[bytes(self._header_name).lower()] = bytes(self._header_value)
        self._header_name = bytearray()
        self._header_value = bytearray()

    def on_headers_finished(self) -> None:
        """Xác định tên trường, loại (văn bản hay file) và hạn mức; từ chối trường lạ hoặc trùng."""
        disposition = self._headers.get(b"content-disposition")
        if disposition is None:
            raise _invalid()
        kind, params = parse_options_header(disposition)
        if kind.lower() != b"form-data" or b"name" not in params:
            raise _invalid()
        try:
            name = params[b"name"].decode("utf-8")
        except UnicodeDecodeError:
            raise _invalid() from None
        has_filename = b"filename" in params
        if name == self.file_field:
            if self.file is not None:
                raise _invalid()
            self._is_file = True
            self._limit = self.max_file_bytes
            raw_type = self._headers.get(b"content-type")
            self.file_content_type = (
                parse_options_header(raw_type)[0].decode("latin-1").lower() if raw_type else None
            )
            raw_name = params.get(b"filename")
            self.file_name = raw_name.decode("utf-8", errors="replace") if raw_name else None
        elif name in self.text_fields and not has_filename:
            if name in self.fields:
                raise _invalid()
            self._is_file = False
            self._limit = self.max_field_bytes
        else:
            raise _invalid()
        self._name = name

    def on_part_data(self, data: bytes, start: int, end: int) -> None:
        """Nối dữ liệu của phần hiện tại; vượt hạn mức thì báo quá lớn."""
        self._buffer += data[start:end]
        if len(self._buffer) > self._limit:
            raise PayloadTooLargeError(
                _FILE_TOO_LARGE_MESSAGE if self._is_file else _TOO_LARGE_MESSAGE
            )

    def on_part_end(self) -> None:
        """Chốt phần hiện tại: file giữ nguyên bytes, văn bản phải là UTF-8."""
        if self._name is None:
            raise _invalid()
        if self._is_file:
            self.file = bytes(self._buffer)
        else:
            try:
                self.fields[self._name] = bytes(self._buffer).decode("utf-8")
            except UnicodeDecodeError:
                raise _invalid() from None
        self._buffer = bytearray()

    def on_end(self) -> None:
        """Parser đã thấy boundary kết thúc."""
        self.ended = True


def parse_multipart(
    body: bytes,
    content_type: str,
    *,
    text_fields: frozenset[str],
    file_field: str,
    max_field_bytes: int,
    max_file_bytes: int,
    max_parts: int = 10,
) -> ParsedForm:
    """Tách body `multipart/form-data` trong RAM.

    Trường lạ, trùng trường, quá số phần, sai boundary hay văn bản không phải UTF-8 thì raise
    `InputValidationError` (mã `multipart_invalid`); quá cỡ thì raise `PayloadTooLargeError`.
    """
    kind, params = parse_options_header(content_type)
    boundary = params.get(b"boundary")
    if kind.lower() != _MULTIPART_TYPE or not boundary or len(boundary) > _MAX_BOUNDARY_BYTES:
        raise _invalid()
    collector = _Collector(
        text_fields=text_fields,
        file_field=file_field,
        max_field_bytes=max_field_bytes,
        max_file_bytes=max_file_bytes,
        max_parts=max_parts,
    )
    callbacks = {
        "on_part_begin": collector.on_part_begin,
        "on_header_field": collector.on_header_field,
        "on_header_value": collector.on_header_value,
        "on_header_end": collector.on_header_end,
        "on_headers_finished": collector.on_headers_finished,
        "on_part_data": collector.on_part_data,
        "on_part_end": collector.on_part_end,
        "on_end": collector.on_end,
    }
    try:
        parser = MultipartParser(boundary, callbacks)  # type: ignore[arg-type]
        parser.write(body)
        parser.finalize()
    except FormParserError:
        raise _invalid() from None
    if not collector.ended:
        raise _invalid()
    return ParsedForm(
        fields=collector.fields,
        file=collector.file,
        file_content_type=collector.file_content_type,
        file_name=collector.file_name,
    )


def parse_urlencoded(
    body: bytes,
    *,
    text_fields: frozenset[str],
    max_field_bytes: int,
    max_parts: int = 10,
) -> ParsedForm:
    """Tách body `application/x-www-form-urlencoded` (form không file), cùng luật với multipart."""
    try:
        pairs = parse_qsl(body.decode("utf-8"), keep_blank_values=True, max_num_fields=max_parts)
    except (UnicodeDecodeError, ValueError):
        raise _invalid() from None
    fields: dict[str, str] = {}
    for name, value in pairs:
        if name not in text_fields or name in fields:
            raise _invalid()
        if len(value.encode("utf-8")) > max_field_bytes:
            raise PayloadTooLargeError(_TOO_LARGE_MESSAGE)
        fields[name] = value
    return ParsedForm(fields=fields, file=None, file_content_type=None)


def parse_form(
    body: bytes,
    content_type: str,
    *,
    text_fields: frozenset[str],
    file_field: str,
    max_field_bytes: int,
    max_file_bytes: int,
) -> ParsedForm:
    """Chọn parser theo `Content-Type`; kiểu khác multipart và urlencoded bị từ chối."""
    if content_type.split(";", 1)[0].strip().lower() == _URLENCODED_TYPE:
        return parse_urlencoded(body, text_fields=text_fields, max_field_bytes=max_field_bytes)
    return parse_multipart(
        body,
        content_type,
        text_fields=text_fields,
        file_field=file_field,
        max_field_bytes=max_field_bytes,
        max_file_bytes=max_file_bytes,
    )
