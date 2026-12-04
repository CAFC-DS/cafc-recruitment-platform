import React from "react";
import { Modal, Button, Spinner, Badge } from "react-bootstrap";
import { ZeroAttributeItem } from "../utils/zeroAttributes";

interface ZeroAttributeWarningModalProps {
  show: boolean;
  title: string;
  // Sentence above the list, e.g. "2 of these reports have attributes graded 0:"
  intro: string;
  items: ZeroAttributeItem[];
  // Optional line under the list
  footnote?: string;
  confirmLabel: string;
  cancelLabel: string;
  onConfirm: () => void;
  onCancel: () => void;
  loading?: boolean;
}

// Warns that one or more reports have attributes graded 0 and names them.
// The scout can go back and fix them, or carry on: a 0 can be a real grade.
const ZeroAttributeWarningModal: React.FC<ZeroAttributeWarningModalProps> = ({
  show,
  title,
  intro,
  items,
  footnote,
  confirmLabel,
  cancelLabel,
  onConfirm,
  onCancel,
  loading = false,
}) => (
  <Modal show={show} onHide={onCancel} centered>
    <Modal.Header
      closeButton
      style={{ backgroundColor: "#000000", color: "white" }}
      className="modal-header-dark"
    >
      <Modal.Title>{title}</Modal.Title>
    </Modal.Header>
    <Modal.Body>
      <p className="mb-2">{intro}</p>
      <div className="border rounded">
        {items.map((item, i) => (
          <div
            key={`${item.label}-${i}`}
            className={`px-3 py-2${i < items.length - 1 ? " border-bottom" : ""}`}
          >
            {items.length > 1 && <div className="fw-semibold small mb-1">{item.label}</div>}
            <div>
              {item.zeros.map((attr) => (
                <Badge key={attr} bg="danger" className="me-1 mb-1 fw-normal">
                  {attr}
                </Badge>
              ))}
            </div>
          </div>
        ))}
      </div>
      {footnote && <p className="text-muted small mt-2 mb-0">{footnote}</p>}
    </Modal.Body>
    <Modal.Footer>
      <Button variant="outline-secondary" onClick={onConfirm} disabled={loading}>
        {loading ? (
          <>
            <Spinner animation="border" size="sm" /> Submitting...
          </>
        ) : (
          confirmLabel
        )}
      </Button>
      <Button variant="primary" onClick={onCancel} disabled={loading}>
        {cancelLabel}
      </Button>
    </Modal.Footer>
  </Modal>
);

export default ZeroAttributeWarningModal;
