"""Memoised pure steps of building and decoding a contract call.

User functions call the same handful of methods (``balanceOf``, ``slot0``,
``positions`` ...) on the same pools and tokens over and over. Every step
below is a pure function of its input — parsing a method signature and
hashing its selector, ABI-encoding scalar arguments, ABI-decoding a result,
checksumming an address — yet each one costs several microseconds of pure
Python (eth_abi validates and dispatches per value, eth_utils re-validates per
call). Remembering the answers turns the repeats into a dict lookup.

Every cache is a bounded LRU, so a long-lived process that sees an endless
stream of distinct inputs stays bounded. Exceptions are never cached: a bad
input raises the library's own error every time, exactly as before.
"""

import functools

import eth_abi
from web3 import Web3

__all__ = ['checksum_address', 'decode', 'encode']

_ENCODE_CACHE_SIZE = 8192
_DECODE_CACHE_SIZE = 8192
_CHECKSUM_CACHE_SIZE = 8192

# Inputs larger than this are encoded/decoded without the cache: they are
# unlikely to repeat, and they would make the bounded caches large.
_MAX_CACHED_ARGS = 8
_MAX_CACHED_SCALAR_LEN = 256
_MAX_CACHED_RESULT_BYTES = 1024


def _scalar_key(args):
    """A hashable key for a list or tuple of scalar arguments, or None.

    Each value is keyed with its exact type: True, 1 and 1.0 compare equal and
    hash alike, but eth_abi encodes (or rejects) them differently. Anything
    that is not a plain str/int/bool/bytes — a list for an array, a tuple for
    a struct, a subclass — is not keyed and takes the uncached path. The
    container type is part of the key too, so the encoder is handed the same
    kind of sequence the caller passed.
    """
    container = type(args)
    if container is not list and container is not tuple:
        return None
    if len(args) > _MAX_CACHED_ARGS:
        return None
    key = []
    for value in args:
        kind = type(value)
        if kind is int or kind is bool:
            key.append((kind, value))
        elif kind is str or kind is bytes:
            if len(value) > _MAX_CACHED_SCALAR_LEN:
                return None
            key.append((kind, value))
        else:
            return None
    return container, tuple(key)


@functools.lru_cache(maxsize=_ENCODE_CACHE_SIZE)
def _encode_cached(types, container, values):
    return eth_abi.encode(types, container(value for _, value in values))


def encode(method_signature, args):
    """``eth_abi.encode(method_signature.input_abi, args)``, memoised for scalar args."""
    key = _scalar_key(args) if method_signature.cacheable else None
    if key is None:
        return eth_abi.encode(method_signature.input_abi, args)
    return _encode_cached(method_signature.input_abi, *key)


@functools.lru_cache(maxsize=_DECODE_CACHE_SIZE)
def _decode_cached(types, raw_bytes):
    return eth_abi.decode(types, raw_bytes)


def decode(method_signature, raw_bytes):
    """``eth_abi.decode(method_signature.output_abi, raw_bytes)``, memoised for short static results.

    Only signatures whose output types are all static are cached
    (``decode_cacheable``): their decoded value is no larger than the raw
    bytes it came from, which bounds every entry. Sharing one decoded value
    between callers is safe because eth_abi decodes to immutable values only:
    ints, strs, bytes, bools, Decimals, and tuples of those.
    """
    if (method_signature.decode_cacheable and type(raw_bytes) is bytes
            and len(raw_bytes) <= _MAX_CACHED_RESULT_BYTES):
        return _decode_cached(method_signature.output_abi, raw_bytes)
    return eth_abi.decode(method_signature.output_abi, raw_bytes)


@functools.lru_cache(maxsize=_CHECKSUM_CACHE_SIZE)
def _checksum_cached(address):
    return Web3.to_checksum_address(address)


def checksum_address(value):
    """``Web3.to_checksum_address(value)``, memoised for address strings."""
    if type(value) is str and len(value) <= 66:
        return _checksum_cached(value)
    return Web3.to_checksum_address(value)
