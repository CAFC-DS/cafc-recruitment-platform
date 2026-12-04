import {
  describeQueuedReport,
  findReportsWithZeroAttributes,
  getZeroAttributes,
} from "./zeroAttributes";

describe("getZeroAttributes", () => {
  it("lists attributes graded 0 on a Player Assessment", () => {
    expect(
      getZeroAttributes({
        assessmentType: "Player Assessment",
        positionAttributes: ["Pace", "Tackling", "Passing"],
        attributeScores: { Pace: 6, Tackling: 0, Passing: 0 },
      }),
    ).toEqual(["Tackling", "Passing"]);
  });

  it("counts an attribute with no score as 0", () => {
    expect(
      getZeroAttributes({
        assessmentType: "Player Assessment",
        positionAttributes: ["Pace", "Heading"],
        attributeScores: { Pace: 7 },
      }),
    ).toEqual(["Heading"]);
  });

  it("falls back to the score keys when position attributes are missing", () => {
    expect(
      getZeroAttributes({
        assessmentType: "Player Assessment",
        attributeScores: { Pace: 0, Heading: 4 },
      }),
    ).toEqual(["Pace"]);
  });

  it("returns nothing when every attribute is graded", () => {
    expect(
      getZeroAttributes({
        assessmentType: "Player Assessment",
        positionAttributes: ["Pace"],
        attributeScores: { Pace: 1 },
      }),
    ).toEqual([]);
  });

  it("ignores Flags and Clips", () => {
    expect(
      getZeroAttributes({ assessmentType: "Flag", attributeScores: { Pace: 0 } }),
    ).toEqual([]);
    expect(
      getZeroAttributes({ assessmentType: "Clips", attributeScores: { Pace: 0 } }),
    ).toEqual([]);
  });
});

describe("findReportsWithZeroAttributes", () => {
  it("keeps only reports with 0s, labelled", () => {
    const reports = [
      {
        name: "A",
        assessmentType: "Player Assessment",
        positionAttributes: ["Pace"],
        attributeScores: { Pace: 0 },
      },
      {
        name: "B",
        assessmentType: "Player Assessment",
        positionAttributes: ["Pace"],
        attributeScores: { Pace: 5 },
      },
      { name: "C", assessmentType: "Flag" },
    ];
    expect(findReportsWithZeroAttributes(reports, (r) => r.name)).toEqual([
      { label: "A", zeros: ["Pace"] },
    ]);
  });
});

describe("describeQueuedReport", () => {
  it("names the player and position", () => {
    expect(
      describeQueuedReport({
        player: { player_name: "Bob Smith" },
        formData: { playerPosition: "LCB(2)" },
      }),
    ).toBe("Bob Smith · LCB(2)");
  });

  it("copes with a missing position or player", () => {
    expect(describeQueuedReport({ player: { player_name: "Bob" } })).toBe("Bob");
    expect(describeQueuedReport({})).toBe("Unknown player");
  });
});
