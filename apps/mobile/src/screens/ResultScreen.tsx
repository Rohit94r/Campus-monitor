import React from "react";
import { Image, ScrollView, StyleSheet, Text, View } from "react-native";
import { Button, StatusBadge, colors } from "../components/ui";
import { pct } from "../lib/format";
import { snapshotSource } from "../lib/api";
import type { RecognizeResult } from "../lib/types";

interface Props {
  result: RecognizeResult;
  placeLabel: string;
  photoUri?: string;
  baseUrl: string;
  token: string;
  onAgain: () => void;
}

export default function ResultScreen({ result, placeLabel, photoUri, baseUrl, token, onAgain }: Props) {
  const p = result.status === "identified" ? result.person : null;
  return (
    <ScrollView contentContainerStyle={st.wrap}>
      <Text style={st.h1}>Result</Text>
      <StatusBadge status={result.status} />
      <View style={st.card}>
        <Text style={st.name}>{p ? p.name : "Unknown / Needs review"}</Text>
        {p ? (
          <Text style={st.sub}>
            {p.role} - {p.person_code}
            {p.department ? ` - ${p.department}` : ""}
          </Text>
        ) : (
          <Text style={st.sub}>
            {result.status === "needs_review"
              ? "Low-confidence match. Queued for manual verification in the dashboard."
              : "No enrolled person matched. Not stored as an identity."}
          </Text>
        )}
        <Text style={st.conf}>Confidence {pct(result.confidence)}</Text>
        <Text style={st.sub}>Location: {placeLabel}</Text>
        <Text style={st.sub}>Seen at {new Date(result.seen_at).toLocaleString()}</Text>
        {result.faces_detected && result.faces_detected > 1 ? (
          <Text style={st.warn}>{result.faces_detected} faces detected; the largest was used. Retake with one person.</Text>
        ) : null}
        {result.deduplicated ? <Text style={st.sub}>Merged with a recent sighting of the same person here.</Text> : null}
      </View>
      <View style={st.row}>
        {photoUri ? (
          <View style={st.imgBox}>
            <Text style={st.sub}>Captured</Text>
            <Image source={{ uri: photoUri }} style={st.img} resizeMode="cover" />
          </View>
        ) : null}
        <View style={st.imgBox}>
          <Text style={st.sub}>Stored snapshot</Text>
          <Image source={snapshotSource(baseUrl, token, result.sighting_id)} style={st.img} resizeMode="cover" />
        </View>
      </View>
      {result.candidates && result.candidates.length > 0 && result.status !== "identified" ? (
        <View style={st.card}>
          <Text style={st.sub}>Closest candidates (for the reviewer)</Text>
          {result.candidates.map((c) => (
            <Text key={c.person_id}>
              {c.name} - {pct(c.confidence)}
            </Text>
          ))}
        </View>
      ) : null}
      <Button title="Scan another" onPress={onAgain} />
    </ScrollView>
  );
}

const st = StyleSheet.create({
  wrap: { padding: 16, gap: 12 },
  h1: { fontSize: 22, fontWeight: "700", color: colors.text },
  card: { backgroundColor: colors.card, padding: 14, borderRadius: 10, borderWidth: 1, borderColor: colors.border, gap: 4 },
  name: { fontSize: 22, fontWeight: "700", color: colors.text },
  sub: { color: colors.muted },
  conf: { fontSize: 18, fontWeight: "600", marginTop: 4 },
  warn: { color: colors.warn },
  row: { flexDirection: "row", gap: 12 },
  imgBox: { flex: 1, gap: 4 },
  img: { width: "100%", aspectRatio: 1, borderRadius: 8, backgroundColor: "#e5e7eb" },
});
