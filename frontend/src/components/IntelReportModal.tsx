import React, { useState, useEffect, useRef } from "react";
import { Modal, Spinner, Alert, Button } from "react-bootstrap";
import axiosInstance from "../axiosInstance";
import { useCurrentUser } from "../hooks/useCurrentUser";
import IntelReportContent, { IntelReportDetails } from "./IntelReportContent";
import ShareLinkModal from "./ShareLinkModal";
import { exportElementToPdf, intelPdfFileName } from "../utils/exportElementToPdf";

interface IntelReportModalProps {
  show: boolean;
  onHide: () => void;
  intelId: number | null;
}

const IntelReportModal: React.FC<IntelReportModalProps> = ({
  show,
  onHide,
  intelId,
}) => {
  const { canManageIntel } = useCurrentUser();
  const [intel, setIntel] = useState<IntelReportDetails | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [exporting, setExporting] = useState(false);
  const [showShareModal, setShowShareModal] = useState(false);
  const contentRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (show && intelId) {
      fetchIntelReport();
    }
  }, [show, intelId]);

  const fetchIntelReport = async () => {
    if (!intelId) return;

    setLoading(true);
    setError("");
    try {
      const response = await axiosInstance.get(`/intel_reports/${intelId}`);
      setIntel(response.data);
    } catch (fetchError: any) {
      console.error("Error fetching intel report:", fetchError);
      setError("Failed to load intel report");
    } finally {
      setLoading(false);
    }
  };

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

  const handleClose = () => {
    setIntel(null);
    setError("");
    setShowShareModal(false);
    onHide();
  };

  return (
    <>
      <Modal show={show && !showShareModal} onHide={handleClose} size="lg" centered>
        <Modal.Header
          closeButton
          style={{ backgroundColor: "#000000", color: "white" }}
          className="modal-header-dark"
        >
          <Modal.Title>{intel ? `${intel.player_name} - Intel Report` : "Intel Report"}</Modal.Title>
        </Modal.Header>
        <Modal.Body>
          {loading && (
            <div className="text-center py-4">
              <Spinner animation="border" />
              <p className="mt-2">Loading intel report...</p>
            </div>
          )}

          {error && <Alert variant="danger">{error}</Alert>}

          {intel && (
            <div ref={contentRef} className="p-1">
              <h5 className="mb-3">{intel.player_name} - Intel Report</h5>
              <IntelReportContent intel={intel} />
            </div>
          )}
        </Modal.Body>
        {intel && (
          <Modal.Footer>
            {canManageIntel && (
              <Button variant="outline-secondary" onClick={() => setShowShareModal(true)}>
                🔗 Share
              </Button>
            )}
            <Button variant="outline-secondary" onClick={handleExportPDF} disabled={exporting}>
              {exporting ? (
                <>
                  <Spinner animation="border" size="sm" className="me-2" />
                  Exporting...
                </>
              ) : (
                <>📄 Export as PDF</>
              )}
            </Button>
            <Button variant="outline-dark" onClick={handleClose}>
              Close
            </Button>
          </Modal.Footer>
        )}
      </Modal>

      {canManageIntel && intelId && (
        <ShareLinkModal
          show={show && showShareModal}
          onHide={() => setShowShareModal(false)}
          reportId={intelId}
          kind="intel"
        />
      )}
    </>
  );
};

export default IntelReportModal;
