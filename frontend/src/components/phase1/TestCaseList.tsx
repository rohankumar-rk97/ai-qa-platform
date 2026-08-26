import { useState } from "react";
import type {
  AutomationCandidacyResult,
  DeduplicationResult,
  TestCase,
} from "../../api/types";
import { Tabs } from "../common/Tabs";
import { TestCaseCard } from "./TestCaseCard";

interface TestCaseListProps {
  testCases: TestCase[];
  dedupResults: DeduplicationResult[];
  candidacyResults: AutomationCandidacyResult[];
}

type FilterId = "all" | "new" | "duplicate" | "deferred";

export function TestCaseList({ testCases, dedupResults, candidacyResults }: TestCaseListProps) {
  const [filter, setFilter] = useState<FilterId>("all");

  const dedupMap = new Map(dedupResults.map((r) => [r.test_case_id, r]));
  const candidacyMap = new Map(candidacyResults.map((r) => [r.test_case_id, r]));

  const filtered = testCases.filter((tc) => {
    if (filter === "all") return true;
    const dedup = dedupMap.get(tc.id);
    const cand = candidacyMap.get(tc.id);
    if (filter === "new") return !dedup || dedup.dedup_status === "new";
    if (filter === "duplicate") return dedup?.dedup_status === "duplicate";
    if (filter === "deferred") return cand && !cand.candidate;
    return true;
  });

  const newCount = testCases.filter(
    (tc) => !dedupMap.get(tc.id) || dedupMap.get(tc.id)?.dedup_status === "new",
  ).length;
  const dupCount = testCases.filter(
    (tc) => dedupMap.get(tc.id)?.dedup_status === "duplicate",
  ).length;
  const deferCount = testCases.filter(
    (tc) => candidacyMap.get(tc.id) && !candidacyMap.get(tc.id)?.candidate,
  ).length;

  const tabs = [
    { id: "all" as const, label: "All", count: testCases.length },
    { id: "new" as const, label: "New", count: newCount },
    { id: "duplicate" as const, label: "Duplicate", count: dupCount },
    { id: "deferred" as const, label: "Deferred", count: deferCount },
  ];

  return (
    <div className="test-case-list">
      <Tabs tabs={tabs} active={filter} onChange={(id) => setFilter(id as FilterId)} />
      <div className="test-case-cards">
        {filtered.map((tc) => (
          <TestCaseCard
            key={tc.id}
            testCase={tc}
            dedupResult={dedupMap.get(tc.id)}
            candidacyResult={candidacyMap.get(tc.id)}
          />
        ))}
        {filtered.length === 0 && <p className="muted">No test cases match this filter.</p>}
      </div>
    </div>
  );
}
