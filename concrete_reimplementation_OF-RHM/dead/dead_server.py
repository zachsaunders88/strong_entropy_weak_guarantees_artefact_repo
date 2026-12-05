#!/usr/bin/env python3
"""Wrapper entry-point for the DEAD v2.0 entropy service."""

from shared.v2.dead.server import serve_forever


def main():
    serve_forever()


if __name__ == "__main__":
    main()
