import { Card } from "./common/Card";
import "./FigmaContextCard.css";

/** Inline Figma logo icon – lucide-react dropped the brand icon in v1.x */
function FigmaIcon({ size = 16 }: { size?: number }) {
  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M5 5.5A3.5 3.5 0 0 1 8.5 2H12v7H8.5A3.5 3.5 0 0 1 5 5.5z" />
      <path d="M12 2h3.5a3.5 3.5 0 1 1 0 7H12V2z" />
      <path d="M12 12.5a3.5 3.5 0 1 1 7 0 3.5 3.5 0 1 1-7 0z" />
      <path d="M5 19.5A3.5 3.5 0 0 1 8.5 16H12v3.5a3.5 3.5 0 1 1-7 0z" />
      <path d="M5 12.5A3.5 3.5 0 0 1 8.5 9H12v7H8.5A3.5 3.5 0 0 1 5 12.5z" />
    </svg>
  );
}

// ─── Types ───────────────────────────────────────────────────────────────────

export interface FigmaDesignSummary {
  file_name: string;
  file_key: string;
  url: string;
  frames_count: number;
  components_count: number;
  text_content_count: number;
  comments_count: number;
  frame_names: string[];
  component_names: string[];
}

export interface ParsedDocumentSummary {
  filename: string;
  content_type: string;
  page_count: number | null;
}

export interface AttachmentContextEvent {
  type: "attachment_context";
  node?: string;
  figma_designs: FigmaDesignSummary[];
  parsed_documents: ParsedDocumentSummary[];
  total_attachments_found: number;
  total_parsed: number;
  extraction_errors: string[];
}

// ─── Component ───────────────────────────────────────────────────────────────

interface FigmaContextCardProps {
  data: AttachmentContextEvent;
}

export function FigmaContextCard({ data }: FigmaContextCardProps) {
  const { figma_designs, parsed_documents, extraction_errors } = data;

  if (figma_designs.length === 0 && parsed_documents.length === 0) {
    return (
      <Card title="Attachments & Designs" subtitle="No Figma designs or documents found">
        <p className="muted">
          No Figma links or parseable attachments were detected on this work item.
        </p>
      </Card>
    );
  }

  return (
    <Card
      title="Attachments & Designs"
      subtitle={`${figma_designs.length} Figma file${figma_designs.length !== 1 ? "s" : ""}, ${parsed_documents.length} document${parsed_documents.length !== 1 ? "s" : ""}`}
      badge={
        <span className="figma-badge">
          <FigmaIcon size={14} />
        </span>
      }
      defaultOpen
    >
      {/* Figma Designs */}
      {figma_designs.length > 0 && (
        <div className="figma-context-section">
          <h4 className="figma-context-heading">Figma Designs</h4>
          {figma_designs.map((design) => (
            <div key={design.file_key} className="figma-design-item">
              <div className="figma-design-header">
                <a
                  href={design.url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="figma-file-link"
                >
                  <FigmaIcon size={14} />
                  {design.file_name}
                </a>
              </div>

              <div className="figma-design-stats">
                <span className="figma-stat" title="Frames / screens">
                  {design.frames_count} frame{design.frames_count !== 1 ? "s" : ""}
                </span>
                <span className="figma-stat" title="Reusable components">
                  {design.components_count} component{design.components_count !== 1 ? "s" : ""}
                </span>
                <span className="figma-stat" title="Text layers extracted">
                  {design.text_content_count} text layer{design.text_content_count !== 1 ? "s" : ""}
                </span>
                <span className="figma-stat" title="Comments on file">
                  {design.comments_count} comment{design.comments_count !== 1 ? "s" : ""}
                </span>
              </div>

              {design.frame_names.length > 0 && (
                <div className="figma-detail-list">
                  <span className="figma-detail-label">Frames:</span>
                  <ul className="figma-names-list">
                    {design.frame_names.map((name) => (
                      <li key={name}>{name}</li>
                    ))}
                  </ul>
                </div>
              )}

              {design.component_names.length > 0 && (
                <div className="figma-detail-list">
                  <span className="figma-detail-label">Components:</span>
                  <ul className="figma-names-list">
                    {design.component_names.map((name) => (
                      <li key={name}>{name}</li>
                    ))}
                  </ul>
                </div>
              )}
            </div>
          ))}
        </div>
      )}

      {/* Parsed Documents */}
      {parsed_documents.length > 0 && (
        <div className="figma-context-section">
          <h4 className="figma-context-heading">Parsed Documents</h4>
          <ul className="parsed-docs-list">
            {parsed_documents.map((doc) => (
              <li key={doc.filename} className="parsed-doc-item">
                <span className="parsed-doc-name">{doc.filename}</span>
                <span className="muted">
                  {doc.content_type}
                  {doc.page_count != null && ` \u00B7 ${doc.page_count} page${doc.page_count !== 1 ? "s" : ""}`}
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}

      {/* Extraction Errors */}
      {extraction_errors.length > 0 && (
        <div className="figma-context-section figma-context-section--errors">
          <h4 className="figma-context-heading figma-context-heading--warn">
            Extraction Warnings ({extraction_errors.length})
          </h4>
          <ul className="figma-errors-list">
            {extraction_errors.map((err, i) => (
              <li key={i} className="figma-error-item">
                {err}
              </li>
            ))}
          </ul>
        </div>
      )}
    </Card>
  );
}
