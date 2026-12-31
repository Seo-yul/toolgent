import tempfile

import pytest

from tests.helpers.backend_apis import fixture_bytes
from toolgent.pipeline.convert import MAX_UPLOAD_BYTES, PipelineError, run
from toolgent.services.toolnames import fastmcp_default_name


def _assert_complete(result):
    assert result.report["ok"] is True
    assert result.report["complete"] is True
    assert result.report["summary"]["skip"] == 0
    assert result.report["summary"]["fail"] == 0
    assert result.yaml.startswith("openapi:")
    assert result.tool_count == len(result.tool_names)


def test_calculator_wsdl():
    r = run(fixture_bytes("calculator.wsdl"), filename="calculator.wsdl")
    assert r.kind == "soap"
    assert r.source_format == "wsdl"
    assert r.tool_names == ["Add", "Divide"]
    assert [d["operation_id"] for d in r.tool_details] == ["Add", "Divide"]
    add = r.tool_details[0]
    assert "Adds" in (add["summary"] or add["description"] or "")
    _assert_complete(r)


def test_legacy_swagger2():
    r = run(fixture_bytes("legacy-swagger.json"), filename="legacy-swagger.json")
    assert r.kind == "rest"
    assert r.source_format == "swagger2"
    assert r.spec["openapi"].startswith("3.")
    assert r.tool_count == 5
    _assert_complete(r)


def test_openapi3_passthrough():
    r = run(fixture_bytes("orders.openapi.yaml"), filename="orders.openapi.yaml")
    assert r.kind == "soap"
    assert r.source_format == "openapi3"
    assert r.tool_names == ["CreateOrder", "GetOrder"]
    _assert_complete(r)


def test_mixed_rejected():
    with pytest.raises(PipelineError) as ei:
        run(fixture_bytes("mixed.openapi.yaml"), filename="mixed.openapi.yaml")
    assert ei.value.code == "mixed"
    assert ei.value.report is None


def test_too_large():
    with pytest.raises(PipelineError) as ei:
        run(b"x" * (MAX_UPLOAD_BYTES + 1))
    assert ei.value.code == "too_large"


def test_unsupported():
    with pytest.raises(PipelineError) as ei:
        run(b"hello: world\n", filename="x.yaml")
    assert ei.value.code == "unsupported"


def test_conversion_error_on_broken_wsdl():
    # XML은 멀쩡하지만 binding이 없는 portType을 가리키는 WSDL
    broken = fixture_bytes("calculator.wsdl").replace(
        b'type="tns:CalculatorPortType"', b'type="tns:NoSuchPortType"'
    )
    with pytest.raises(PipelineError) as ei:
        run(broken, filename="broken.wsdl")
    assert ei.value.code == "conversion"
    assert ei.value.report is None


def test_verify_failure_carries_report():
    empty = b'{"openapi":"3.0.3","info":{"title":"t","version":"1"},"paths":{}}'
    with pytest.raises(PipelineError) as ei:
        run(empty, filename="empty.json")
    assert ei.value.code == "verify"
    assert ei.value.report["ok"] is False
    assert any(r["status"] == "fail" for r in ei.value.report["results"])


_IMPORTING_WSDL = """<definitions xmlns="http://schemas.xmlsoap.org/wsdl/"
    xmlns:soap="http://schemas.xmlsoap.org/wsdl/soap/" xmlns:xs="http://www.w3.org/2001/XMLSchema"
    xmlns:p="urn:p" xmlns:t="urn:t" targetNamespace="urn:t">
  <types><xs:schema targetNamespace="urn:t">
    <xs:import namespace="urn:p" schemaLocation="{location}"/>
  </xs:schema></types>
  <message name="in"><part name="body" element="p:Req"/></message>
  <message name="out"><part name="body" element="p:Req"/></message>
  <portType name="PT"><operation name="Op">
    <input message="t:in"/><output message="t:out"/>
  </operation></portType>
  <binding name="B" type="t:PT">
    <soap:binding style="document" transport="http://schemas.xmlsoap.org/soap/http"/>
    <operation name="Op"><soap:operation soapAction="op"/>
      <input><soap:body use="literal"/></input><output><soap:body use="literal"/></output>
    </operation>
  </binding>
  <service name="S"><port name="P" binding="t:B">
    <soap:address location="http://backend.invalid/op"/>
  </port></service>
</definitions>"""

_HOST_XSD = """<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema" targetNamespace="urn:p"
    elementFormDefault="qualified">
  <xs:element name="Req"><xs:complexType><xs:sequence>
    <xs:element name="HostOnlyField" type="xs:string"/>
  </xs:sequence></xs:complexType></xs:element>
</xs:schema>"""


def test_wsdl_cannot_import_a_file_on_the_host(tmp_path):
    # 올린 WSDL 이 서버의 다른 XSD 를 가리켜도 그 내용이 스펙에 들어오지 않는다(forbid_external).
    # 오류에는 파일 이름만 남고 그 파일이나 변환이 쓴 임시 파일의 경로는 남지 않는다
    host_xsd = tmp_path / "private.xsd"
    host_xsd.write_text(_HOST_XSD)
    for location in (str(host_xsd), "../private.xsd", "private.xsd"):
        wsdl = _IMPORTING_WSDL.format(location=location).encode()
        with pytest.raises(PipelineError) as ei:
            run(wsdl, filename="importing.wsdl")
        assert ei.value.code == "conversion"
        assert "private.xsd" in str(ei.value)
        assert str(tmp_path) not in str(ei.value)
        assert tempfile.gettempdir() not in str(ei.value)


def test_soap_operation_names_are_the_names_fastmcp_exposes():
    # 변환이 긴 이름을 56자로 줄이고 이어진 밑줄을 하나로 모은다. 그래서 operationId 와 노출 이름이
    # 같다
    wsdl = fixture_bytes("calculator.wsdl").decode()
    long = "GetCustomerAccountTransactionHistoryByDateRangeAndBranchCode"
    for name, expected in ((long, long[:56]), ("Get__Order", "Get_Order")):
        content = wsdl.replace('name="Add"', f'name="{name}"')
        content = content.replace('"tns:Add"', f'"tns:{name}"')
        names = run(content.encode(), filename="long.wsdl").tool_names
        assert expected in names
        assert [fastmcp_default_name(n) for n in names] == names
