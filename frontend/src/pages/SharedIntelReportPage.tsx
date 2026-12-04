import React, { useEffect, useRef, useState } from "react";
import { useParams } from "react-router-dom";
import { Container, Alert, Spinner, Button } from "react-bootstrap";
import axios from "axios";

import IntelReportContent, { IntelReportDetails } from "../components/IntelReportContent";
import { exportElementToPdf, intelPdfFileName } from "../utils/exportElementToPdf";

/**
 * Public view of an intel report opened from a share link. No login: it uses
 * plain axios (not axiosInstance) so a 401/403 never redirects to the login
 * page.
 */
const SharedIntelReportPage: React.FC = () => {
  const { token } = useParams<{ token: string }>();
  const [intel, setIntel] = useState<IntelReportDetails | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [exporting, setExporting] = useState(false);
  const contentRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const fetchIntel = async () => {
      if (!token) {
        setError("No share token provided");
        setLoading(false);
        return;
      }
      try {
        const baseURL = process.env.REACT_APP_API_URL || "http://localhost:8000";
        const response = await axios.get(`${baseURL}/public/intel/${token}`);
        setIntel(response.data);
      } catch (err: any) {
        console.error("Error fetching shared intel report:", err);
        if (err.response?.status === 404) {
          setError("Share link not found");
        } else if (err.response?.status === 403) {
          setError(err.response.data?.detail || "This share link has expired or been revoked");
        } else {
          setError("Failed to load report. Please check the link and try again.");
        }
      } finally {
        setLoading(false);
      }
    };
    fetchIntel();
  }, [token]);

  const handleExportPDF = async () => {
    if (!contentRef.current || !intel) return;
    setExporting(true);
    try {
      await exportElementToPdf(contentRef.current, intelPdfFileName(intel.player_name));
    } catch (exportError) {
      console.error("Error generating PDF:", exportError);
      alert("Failed to generate PDF. Please try again.");
    } finally {
      setExporting(false);
    }
  };

  if (loading) {
    return (
      <Container
        className="d-flex justify-content-center align-items-center"
        style={{ minHeight: "100vh" }}
      >
        <div className="text-center">
          <Spinner animation="border" role="status" />
          <p className="mt-3">Loading shared report...</p>
        </div>
      </Container>
    );
  }

  if (error) {
    return (
      <Container className="mt-5">
        <Alert variant="danger">
          <Alert.Heading>Access Denied</Alert.Heading>
          <p>{error}</p>
        </Alert>
      </Container>
    );
  }

  if (!intel) return null;

  return (
    <div style={{ backgroundColor: "var(--color-background)", minHeight: "100vh", color: "var(--color-text)" }}>
      <Container className="py-4" style={{ maxWidth: 900 }}>
        <div className="mb-4 d-flex justify-content-between align-items-center">
          <h3 className="mb-0">{intel.player_name} - Intel Report</h3>
          <Button variant="dark" onClick={handleExportPDF} disabled={exporting}>
            {exporting ? "Exporting..." : "📄 Export as PDF"}
          </Button>
        </div>
        <div ref={contentRef} className="p-1">
          <IntelReportContent intel={intel} />
        </div>
      </Container>
      <div className="text-center py-4 text-muted">
        <small>This report was shared via a secure link</small>
      </div>
    </div>
  );
};

export default SharedIntelReportPage;
