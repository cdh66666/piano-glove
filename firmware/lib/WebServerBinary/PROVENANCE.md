# WebServerBinary

Vendored from Arduino-ESP32 2.0.11 `libraries/WebServer`, used by PlatformIO
framework-arduinoespressif32 3.20011.230801. Original LGPL 2.1-or-later notices
are preserved in each source file.

Upstream: https://github.com/espressif/arduino-esp32/tree/2.0.11/libraries/WebServer

Local changes:

* Preserve embedded NUL bytes in binary PGL uploads using `String(buf, length)`.
* Reject buffered plain request bodies over 16,384 bytes before allocation.
  Larger PGLs use the application-level begin/chunk/commit endpoints (384-byte
  raw chunks). URL-encoded controls and raw bodies are supported; multipart is
  explicitly rejected instead of entering upstream's blocking form parser.
* r33.0: `handleClient()` serves up to 8 connections without waiting for any of
  them. Request bytes are collected per connection and parsed only when complete
  (headers <= 8 KB, body <= 16 KB); responses are queued (RAM, flash pages, or a
  `sendProducer` callback that reads a file block by block) and pushed with
  nonblocking `MSG_DONTWAIT`. A weak phone or an empty browser preconnect no
  longer delays servo feedback, USB commands or other phones. Before, one slow
  page load delayed a USB command by 2.8 s.
* HTTP/1.1 keep-alive (idle 40 s, a started request 8 s, a stalled response 12 s).
  This lwIP build retransmits a lost SYN after 3 s; one connection per status
  poll made that a visible "disconnected".
* Pages are embedded gzip-compressed (`send_gzip`).
* The wait handler remains for parsing; motion is serviced on the same loop.

Project firmware uses the local library rather than mutating a toolchain package.
