"""Shared SDK exception hierarchy tests."""

from leafage import (
    BlockNotFoundError,
    ContractCallError,
    ContractCallInvalidInputError,
    ContractCallServiceError,
    ContractExecutionError,
    ContractResultDecodeError,
    LeafageError,
)


class TestContractResultDecodeErrorHierarchy:

    def test_decode_error_is_contract_call_error(self):
        assert issubclass(ContractResultDecodeError, ContractCallError)
        assert issubclass(ContractResultDecodeError, LeafageError)

    def test_decode_error_is_sibling_of_execution_and_service(self):
        assert not issubclass(ContractResultDecodeError, ContractExecutionError)
        assert not issubclass(ContractResultDecodeError, ContractCallServiceError)
        assert not issubclass(ContractExecutionError, ContractResultDecodeError)


class TestErrorHierarchy:

    def test_execution_is_contract_call_error(self):
        assert issubclass(ContractExecutionError, ContractCallError)

    def test_service_is_contract_call_error(self):
        assert issubclass(ContractCallServiceError, ContractCallError)

    def test_invalid_input_is_contract_call_error(self):
        assert issubclass(ContractCallInvalidInputError, ContractCallError)

    def test_execution_and_service_are_siblings(self):
        """ContractExecutionError 和 ContractCallServiceError 互不包含"""
        assert not issubclass(ContractExecutionError, ContractCallServiceError)
        assert not issubclass(ContractCallServiceError, ContractExecutionError)

    def test_contract_errors_inherit_from_leafage_error(self):
        assert issubclass(ContractCallError, LeafageError)
        assert issubclass(ContractExecutionError, LeafageError)
        assert issubclass(ContractCallServiceError, LeafageError)
        assert issubclass(ContractCallInvalidInputError, LeafageError)

    def test_block_not_found_inherits_from_leafage_error(self):
        assert issubclass(BlockNotFoundError, LeafageError)

    def test_block_not_found_is_not_contract_call_error(self):
        """BlockNotFoundError 是独立分支，不属于 ContractCallError"""
        assert not issubclass(BlockNotFoundError, ContractCallError)
