"use client";
import SightingExplorer from "@/components/SightingExplorer";
import { PageHeader } from "@/components/ui";

export default function SightingsPage() {
  return (
    <>
      <PageHeader title="Sighting search" subtitle="Filter by person, role, camera, date range, confidence, status and source." />
      <SightingExplorer />
    </>
  );
}
