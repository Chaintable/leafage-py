PROTO_DIR := leafage/_grpc_client/proto
GEN_DIR := $(PROTO_DIR)/_generated
PROTO_FILES := $(wildcard $(PROTO_DIR)/*.proto)

.PHONY: proto clean-proto

# 从 emulator/proxy/api/leafage/v1/leafage.proto 拷贝而来，见 $(PROTO_DIR)/leafage.proto。
# 需要 grpcio-tools：pip install "grpcio-tools>=1.70"
proto:
	@mkdir -p $(GEN_DIR)
	@touch $(GEN_DIR)/__init__.py
	python -m grpc_tools.protoc \
		-I$(PROTO_DIR) \
		--python_out=$(GEN_DIR) \
		--grpc_python_out=$(GEN_DIR) \
		$(PROTO_FILES)

clean-proto:
	rm -f $(GEN_DIR)/*_pb2.py $(GEN_DIR)/*_pb2_grpc.py
