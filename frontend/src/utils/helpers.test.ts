import { calculateAge } from "./age";
import { getAttributeGroup } from "./attributeGroups";
import { getPlayerProfilePath, getPlayerProfilePathFromSource } from "./playerNavigation";
import { extractVSSScore, formatVSSScore, isArchivedReport } from "./reportUtils";
import { containsAccentInsensitive, normalizeText, sortByTextAccentInsensitive } from "./textNormalization";

test("search text ignores accents and case", () => {
  expect(normalizeText("Óscar MÜLLER")).toBe("oscar muller");
  expect(containsAccentInsensitive("Curaçao", "curacao")).toBe(true);
  expect(containsAccentInsensitive("Curacao", "Curaçao")).toBe(true);
  expect(containsAccentInsensitive("Panama", "curacao")).toBe(false);
  expect(sortByTextAccentInsensitive(["Zurich", "Óscar", "Adam"], (x) => x)).toEqual(["Adam", "Óscar", "Zurich"]);
});

describe("age", () => {
  beforeEach(() => jest.useFakeTimers().setSystemTime(new Date(2027, 0, 1, 12)));
  afterEach(() => jest.useRealTimers());

  test.each([
    ["2004-01-01", "23"], // birthday today
    ["2004-01-02", "22"], // birthday tomorrow
    ["2030-01-01", "-"], // in the future
    ["not a date", "-"],
    [null, "-"],
    [undefined, "-"],
  ])("%s gives %s", (born, age) => expect(calculateAge(born)).toBe(age));
});

test("a player opens on the page for their kind of id", () => {
  const path = (player: object) => getPlayerProfilePath(player as Parameters<typeof getPlayerProfilePath>[0]);
  expect(path({ universal_id: "external_7", cafc_player_id: 9 })).toBe("/player/7");
  expect(path({ universal_id: "internal_9", player_id: 7 })).toBe("/player-profile/9");
  expect(path({ cafc_player_id: 9 })).toBe("/player-profile/9");
  expect(path({ player_id: 7 })).toBe("/player/7");
  expect(getPlayerProfilePathFromSource("internal", 9)).toBe("/player-profile/9");
  expect(getPlayerProfilePathFromSource("external", 7)).toBe("/player/7");
});

test("an attribute's group comes from the position first, then the name", () => {
  expect(getAttributeGroup("Aerial Ability", { "Aerial Ability": "DEFENDING" }).group).toBe("DEFENDING");
  expect(getAttributeGroup("Aerial Ability").group).toBe("ATTACKING");
  expect(getAttributeGroup("Aerial Ability", { "Aerial Ability": "something new" }).group).toBe("ATTACKING");
  expect(getAttributeGroup("Never seen").group).toBe("PHYSICAL / PSYCHOLOGICAL");
  expect(getAttributeGroup("Shot Stopping")).toEqual({ group: "DEFENDING", order: 3 });
});

test("archived reports and their VSS score", () => {
  expect(extractVSSScore("Good game. vss score: 30")).toBe("30");
  expect(extractVSSScore("No score here")).toBeNull();
  expect(extractVSSScore("")).toBeNull();
  expect(formatVSSScore("30")).toBe("30/32");
  expect(isArchivedReport({ is_archived: true })).toBe(true);
  expect(isArchivedReport(undefined)).toBe(false);
});
