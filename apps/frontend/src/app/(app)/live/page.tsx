"use client";
import SightingExplorer from "@/components/SightingExplorer";
import { PageHeader } from "@/components/ui";

export default function LivePage() {
  return (
    <>
      <PageHeader title="Live sightings" subtitle="Newest activity first. Repeated hits within the dedup window update the same row." />
      <SightingExplorer live />
    </>
  );
}
