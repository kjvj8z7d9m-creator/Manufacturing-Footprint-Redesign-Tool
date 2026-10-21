import { useApi } from "../hooks";
import { ErrorBox, Panel, Status, Table } from "../components/ui";

export default function Assumptions() {
  const { data, error } = useApi<any[]>("/assumptions");
  return (
    <>
      <div className="page-head">
        <h1>Assumptions</h1>
        <p>Every assumption the numbers rely on, with its owner and status. Edit them in <code>config/</code>.</p>
      </div>
      <ErrorBox error={error} />
      <Panel title={`${data?.length ?? 0} assumptions`}>
        <Table rows={data ?? []} cols={[
          { key: "area", label: "Area" }, { key: "item", label: "Item" }, { key: "value", label: "Value" },
          { key: "rationale", label: "Rationale" }, { key: "owner", label: "Owner" },
          { key: "status", label: "Status", render: (r) => <Status value={r.status} /> },
          { key: "rows_affected", label: "Rows", align: "right" }, { key: "source", label: "Source" },
        ]} />
      </Panel>
    </>
  );
}
