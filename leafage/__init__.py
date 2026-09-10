from importlib.metadata import version as _pkg_version, PackageNotFoundError

try:
    __version__ = _pkg_version("leafage-py")
except PackageNotFoundError:  # 源码树里没装时（未 build）
    __version__ = "0+unknown"

from ._chain import ChainState
from ._call import Call
from ._evm import EVM
from ._errors import (
    LeafageError,
    BlockNotFoundError,
    ContractCallError,
    ContractCallInvalidInputError,
    ContractExecutionError,
    ContractResultDecodeError,
    ContractCallServiceError,
)

__all__ = [
    '__version__',
    'ChainState',
    'EVM',
    'Call',
    'LeafageError',
    'BlockNotFoundError',
    'ContractCallError',
    'ContractCallInvalidInputError',
    'ContractExecutionError',
    'ContractResultDecodeError',
    'ContractCallServiceError',
]
