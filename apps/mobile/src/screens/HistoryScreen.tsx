import React from "react";
import { FlatList, Pressable, StyleSheet, Text, View } from "react-native";
import { StatusBadge, colors } from "../components/ui";
import { pct } from "../lib/format";
import type { HistoryItem } from "../lib/types";

export default function HistoryScreen({ items, onOpen }: { items: HistoryItem[]; onOpen: (i: HistoryItem) => void }) {
  return (
    <View style={{ flex: 1 }}>
      <Text style={st.h1}>Recent results</Text>
      <FlatList
        data={items}
        keyExtractor={(i) => i.result.sighting_id + i.at}
        contentContainerStyle={{ padding: 16, gap: 10 }}
        ListEmptyComponent={<Text style={st.empty}>Nothing yet. Results from this session appear here (kept in memory only, cleared when the app closes).</Text>}
        renderItem={({ item }) => (
          <Pressable style={st.row} onPress={() => onOpen(item)}>
            <View style={{ flex: 1, gap: 4 }}>
              <Text style={st.name}>{item.result.status === "identified" && item.result.person ? item.result.person.name : "Unknown / Needs review"}</Text>
              <Text style={st.sub}>
                {item.placeLabel} - {new Date(item.at).toLocaleTimeString()}
              </Text>
              <StatusBadge status={item.result.status} />
            </View>
            <Text style={st.conf}>{pct(item.result.confidence)}</Text>
          </Pressable>
        )}
      />
    </View>
  );
}

const st = StyleSheet.create({
  h1: { fontSize: 22, fontWeight: "700", color: colors.text, padding: 16, paddingBottom: 0 },
  empty: { color: colors.muted },
  row: { flexDirection: "row", alignItems: "center", backgroundColor: colors.card, padding: 14, borderRadius: 10, borderWidth: 1, borderColor: colors.border },
  name: { fontSize: 16, fontWeight: "600", color: colors.text },
  sub: { color: colors.muted },
  conf: { fontSize: 18, fontWeight: "700" },
});
