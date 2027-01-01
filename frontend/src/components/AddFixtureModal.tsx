import React, { useState, useEffect } from "react";
import {
  Modal,
  Form,
  Button,
  Spinner,
  Toast,
  ToastContainer,
} from "react-bootstrap";
import axiosInstance from "../axiosInstance";
import { containsAccentInsensitive } from "../utils/textNormalization";

interface Team {
  name: string;
  id: number;
  type: string | null;
  countryId: number | null;
  countryName: string | null;
  skillCornerId: number | null;
  heimspielId: number | null;
  wyscoutId: number | null;
}

interface AddFixtureModalProps {
  show: boolean;
  onHide: () => void;
}

const AddFixtureModal: React.FC<AddFixtureModalProps> = ({ show, onHide }) => {
  const [formData, setFormData] = useState({
    homeTeam: "",
    awayTeam: "",
    date: "",
    homeTeamId: null as number | null,
    awayTeamId: null as number | null,
    homeTeamType: null as string | null,
    awayTeamType: null as string | null,
    homeTeamCountryId: null as number | null,
    awayTeamCountryId: null as number | null,
    homeTeamCountryName: null as string | null,
    awayTeamCountryName: null as string | null,
    homeTeamSkillCornerId: null as number | null,
    awayTeamSkillCornerId: null as number | null,
    homeTeamHeimspielId: null as number | null,
    awayTeamHeimspielId: null as number | null,
    homeTeamWyscoutId: null as number | null,
    awayTeamWyscoutId: null as number | null,
  });
  const [teams, setTeams] = useState<Team[]>([]);
  const [homeSearch, setHomeSearch] = useState("");
  const [awaySearch, setAwaySearch] = useState("");
  const [showHomeDropdown, setShowHomeDropdown] = useState(false);
  const [showAwayDropdown, setShowAwayDropdown] = useState(false);
  const [loadingTeams, setLoadingTeams] = useState(false);
  const [loading, setLoading] = useState(false);
  const [showToast, setShowToast] = useState(false);
  const [toastMessage, setToastMessage] = useState("");
  const [toastVariant, setToastVariant] = useState("success");

  // Fetch teams when modal opens
  useEffect(() => {
    if (show) {
      fetchTeams();
    }
  }, [show]);

  const fetchTeams = async () => {
    setLoadingTeams(true);
    try {
      const response = await axiosInstance.get("/teams-with-ids");
      setTeams(response.data.teams || []);
    } catch (error) {
      console.error("Error fetching teams:", error);
      setToastMessage("Error loading teams. Please try again.");
      setToastVariant("danger");
      setShowToast(true);
    } finally {
      setLoadingTeams(false);
    }
  };

  const handleChange = (
    e: React.ChangeEvent<
      HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement
    >,
  ) => {
    const { name, value } = e.target;
    setFormData({ ...formData, [name]: value });
  };

  const handleTeamSelect = (field: "homeTeam" | "awayTeam", team: Team) => {
    if (field === "homeTeam") {
      setFormData({
        ...formData,
        homeTeam: team.name,
        homeTeamId: team.id,
        homeTeamType: team.type,
        homeTeamCountryId: team.countryId,
        homeTeamCountryName: team.countryName,
        homeTeamSkillCornerId: team.skillCornerId,
        homeTeamHeimspielId: team.heimspielId,
        homeTeamWyscoutId: team.wyscoutId,
      });
      setHomeSearch(team.name);
      setShowHomeDropdown(false);
    } else {
      setFormData({
        ...formData,
        awayTeam: team.name,
        awayTeamId: team.id,
        awayTeamType: team.type,
        awayTeamCountryId: team.countryId,
        awayTeamCountryName: team.countryName,
        awayTeamSkillCornerId: team.skillCornerId,
        awayTeamHeimspielId: team.heimspielId,
        awayTeamWyscoutId: team.wyscoutId,
      });
      setAwaySearch(team.name);
      setShowAwayDropdown(false);
    }
  };

  const filterTeams = (searchTerm: string) => {
    if (!searchTerm) return [];
    return teams
      .filter((team) => containsAccentInsensitive(team.name, searchTerm)) // "Curacao" finds "Curaçao"
      .slice(0, 10); // Limit to 10 results
  };

  const handleClear = () => {
    setFormData({
      homeTeam: "",
      awayTeam: "",
      date: "",
      homeTeamId: null,
      awayTeamId: null,
      homeTeamType: null,
      awayTeamType: null,
      homeTeamCountryId: null,
      awayTeamCountryId: null,
      homeTeamCountryName: null,
      awayTeamCountryName: null,
      homeTeamSkillCornerId: null,
      awayTeamSkillCornerId: null,
      homeTeamHeimspielId: null,
      awayTeamHeimspielId: null,
      homeTeamWyscoutId: null,
      awayTeamWyscoutId: null,
    });
    setHomeSearch("");
    setAwaySearch("");
    setShowHomeDropdown(false);
    setShowAwayDropdown(false);
  };

  const handleSubmit = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    // Manual matches must reference real squads by id - the canonical
    // fixtures table resolves team names from the squads dimension.
    if (formData.homeTeamId === null || formData.awayTeamId === null) {
      setToastMessage("Please select both teams from the search results.");
      setToastVariant("danger");
      setShowToast(true);
      return;
    }
    setLoading(true);
    try {
      const { data } = await axiosInstance.post("/matches", formData);
      if (data?.existing_match) {
        const { home_team, away_team, date } = data.existing_match;
        const day = String(date).slice(0, 10).split("-").reverse().join("/");
        setToastMessage(`Not added: ${home_team} vs ${away_team} (${day}) is already in the system. Search for it instead.`);
        setToastVariant("warning");
        setShowToast(true);
        return; // the form stays open so a wrong team or date can be corrected
      }
      setToastMessage("Fixture added successfully!");
      setToastVariant("success");
      setShowToast(true);
      handleClear(); // Clear form data on successful submission
      onHide(); // Close the modal after successful submission
    } catch (error) {
      console.error("Error adding fixture:", error);
      setToastMessage("Error adding fixture. Please try again.");
      setToastVariant("danger");
      setShowToast(true);
    } finally {
      setLoading(false);
    }
  };

  return (
    <>
      <Modal show={show} onHide={onHide}>
        <Modal.Header
          closeButton
          style={{ backgroundColor: "#000000", color: "white" }}
          className="modal-header-dark"
        >
          <Modal.Title>Add New Fixture</Modal.Title>
        </Modal.Header>
        <Modal.Body>
          {loadingTeams ? (
            <div className="text-center p-4">
              <Spinner animation="border" />
              <p className="mt-2">Loading teams...</p>
            </div>
          ) : (
            <Form onSubmit={handleSubmit}>
              <Form.Group className="mb-3" controlId="homeTeam">
                <Form.Label className="mb-2">Home Team</Form.Label>
                <div style={{ position: "relative" }}>
                  <>
                      <Form.Control
                        type="text"
                        placeholder="Search for home team..."
                        value={homeSearch}
                        onChange={(e) => {
                          setHomeSearch(e.target.value);
                          setShowHomeDropdown(true);
                          setFormData({ ...formData, homeTeam: "", homeTeamId: null });
                        }}
                        onFocus={() => setShowHomeDropdown(true)}
                        required={!formData.homeTeam}
                      />
                      {formData.homeTeam && (
                        <small className="text-success">
                          ✓ Selected: {formData.homeTeam}
                        </small>
                      )}
                      {showHomeDropdown && homeSearch && (
                        <div
                          style={{
                            position: "absolute",
                            top: "100%",
                            left: 0,
                            right: 0,
                            maxHeight: "200px",
                            overflowY: "auto",
                            backgroundColor: "var(--color-surface)",
                            border: "1px solid var(--color-border)",
                            borderRadius: "0.25rem",
                            zIndex: 1000,
                            marginTop: "2px",
                          }}
                        >
                          {filterTeams(homeSearch).length > 0 ? (
                            filterTeams(homeSearch).map((team) => (
                              <div
                                key={`home-${team.id}`}
                                onClick={() => handleTeamSelect("homeTeam", team)}
                                style={{
                                  padding: "8px 12px",
                                  cursor: "pointer",
                                  borderBottom: "1px solid var(--color-border)",
                                }}
                                onMouseEnter={(e) =>
                                  (e.currentTarget.style.backgroundColor = "var(--color-border)")
                                }
                                onMouseLeave={(e) =>
                                  (e.currentTarget.style.backgroundColor = "var(--color-surface)")
                                }
                              >
                                {team.name}
                              </div>
                            ))
                          ) : (
                            <div style={{ padding: "8px 12px", color: "var(--color-text-muted)" }}>
                              No teams found
                            </div>
                          )}
                        </div>
                      )}
                    </>
                </div>
              </Form.Group>
              <Form.Group className="mb-3" controlId="awayTeam">
                <Form.Label className="mb-2">Away Team</Form.Label>
                <div style={{ position: "relative" }}>
                  <>
                      <Form.Control
                        type="text"
                        placeholder="Search for away team..."
                        value={awaySearch}
                        onChange={(e) => {
                          setAwaySearch(e.target.value);
                          setShowAwayDropdown(true);
                          setFormData({ ...formData, awayTeam: "", awayTeamId: null });
                        }}
                        onFocus={() => setShowAwayDropdown(true)}
                        required={!formData.awayTeam}
                      />
                      {formData.awayTeam && (
                        <small className="text-success">
                          ✓ Selected: {formData.awayTeam}
                        </small>
                      )}
                      {showAwayDropdown && awaySearch && (
                        <div
                          style={{
                            position: "absolute",
                            top: "100%",
                            left: 0,
                            right: 0,
                            maxHeight: "200px",
                            overflowY: "auto",
                            backgroundColor: "var(--color-surface)",
                            border: "1px solid var(--color-border)",
                            borderRadius: "0.25rem",
                            zIndex: 1000,
                            marginTop: "2px",
                          }}
                        >
                          {filterTeams(awaySearch).length > 0 ? (
                            filterTeams(awaySearch).map((team) => (
                              <div
                                key={`away-${team.id}`}
                                onClick={() => handleTeamSelect("awayTeam", team)}
                                style={{
                                  padding: "8px 12px",
                                  cursor: "pointer",
                                  borderBottom: "1px solid var(--color-border)",
                                }}
                                onMouseEnter={(e) =>
                                  (e.currentTarget.style.backgroundColor = "var(--color-border)")
                                }
                                onMouseLeave={(e) =>
                                  (e.currentTarget.style.backgroundColor = "var(--color-surface)")
                                }
                              >
                                {team.name}
                              </div>
                            ))
                          ) : (
                            <div style={{ padding: "8px 12px", color: "var(--color-text-muted)" }}>
                              No teams found
                            </div>
                          )}
                        </div>
                      )}
                    </>
                </div>
              </Form.Group>
              <Form.Group className="mb-3" controlId="date">
                <Form.Label>Date</Form.Label>
                <Form.Control
                  type="date"
                  name="date"
                  value={formData.date}
                  onChange={handleChange}
                  required
                />
              </Form.Group>
              <div className="d-flex justify-content-between">
                <Button variant="primary" type="submit" disabled={loading}>
                  {loading ? <Spinner animation="border" size="sm" /> : "Submit"}
                </Button>
                <Button
                  variant="secondary"
                  type="button"
                  onClick={handleClear}
                  disabled={loading}
                >
                  Clear
                </Button>
              </div>
            </Form>
          )}
        </Modal.Body>
      </Modal>

      <ToastContainer position="top-end" className="p-3">
        <Toast
          onClose={() => setShowToast(false)}
          show={showToast}
          delay={3000}
          autohide
          bg={toastVariant}
        >
          <Toast.Header>
            <strong className="me-auto">Notification</strong>
          </Toast.Header>
          <Toast.Body className={toastVariant === "danger" ? "text-white" : ""}>
            {toastMessage}
          </Toast.Body>
        </Toast>
      </ToastContainer>
    </>
  );
};

export default AddFixtureModal;
