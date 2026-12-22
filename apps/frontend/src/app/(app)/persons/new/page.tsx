"use client";
import { useRouter } from "next/navigation";
import PersonForm from "@/components/PersonForm";
import { Card, PageHeader } from "@/components/ui";
import { useAuth } from "@/lib/auth";

export default function NewPersonPage() {
  const router = useRouter();
  const { can } = useAuth();
  if (!can("operator")) return <p className="text-sm text-slate-600">Operator or admin role required.</p>;
  return (
    <>
      <PageHeader title="Add person" subtitle="Create the record first, then upload 1-5 clear enrollment photos on the next screen." />
      <Card className="max-w-3xl">
        <PersonForm onSaved={(p) => router.push(`/persons/${p.id}`)} onCancel={() => router.push("/persons")} />
      </Card>
    </>
  );
}
