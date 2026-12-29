import { laborText } from "../../lib/labor";
import { Section, useCompanySections, type CompanyProps } from "./companySections";
import TaskTemplatesCard from "./TaskTemplatesCard";

/* Settings › Job defaults: how every job behaves unless someone changes it on the job. */
export default function JobDefaults(props: CompanyProps) {
  const { saveOf, sw, jobSwitch, visibility } = useCompanySections(props);
  return (
    <div>
      <h2 className="mb-5 text-base font-semibold text-ink-primary">Job defaults</h2>
      <div className="space-y-5">
        <Section title="Job timer" save={saveOf("time")}>
          {sw("clock_wo_enabled", "Job and task timer")}
          {props.co?.clock_wo_enabled !== false && jobSwitch()}
          {sw("clock_labour_billing", laborText("Bill labour from the timer"), "Time × the tech's rate")}
        </Section>
        <Section title="Comments and files on jobs" hint="How new ones start. Each can still be switched." save={saveOf("visibility")}>
          {visibility("default_comment_visibility", "New comments")}
          {visibility("default_file_visibility", "New files and photos")}
        </Section>
        <Section title="Waiting for parts" save={saveOf("parts")}>
          {sw("part_arrived_alerts", "Part arrived alerts", "Tells the job's technician. Customers aren't messaged.")}
        </Section>
        <Section title="Tasks" save={saveOf("tasks")}>
          {sw("require_checklist_done_default", "Finish the checklist before a task can be done",
            "New tasks start this way; each task can still turn it on or off.")}
        </Section>
        <TaskTemplatesCard />
      </div>
    </div>
  );
}
