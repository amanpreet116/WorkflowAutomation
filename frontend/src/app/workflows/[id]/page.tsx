import { WorkflowBuilder } from "@/components/workflow-builder";

export default function WorkflowBuilderPage({
  params,
}: {
  params: { id: string };
}) {
  return <WorkflowBuilder workflowId={params.id} />;
}
