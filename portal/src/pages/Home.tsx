/**
 * Where tenant roles land. A row of large buttons opens the main screens (owner, 2026-12-07):
 * Ask, Upload, Ingestion history and Users, each only for the roles that see that screen in
 * the navigation. Each button has an original illustration bundled with the portal, its
 * screen's name and one line under it. Nothing here reads tenant content.
 *
 * The bolder look, second step (owner, 2026-12-13): the welcome heading stands on a navy band
 * across the page's content (white on navy, the banner's own colours; theme.ts has the
 * contrast), and a button lifts slightly under the pointer (home.css).
 */

import Container from "@cloudscape-design/components/container";
import ContentLayout from "@cloudscape-design/components/content-layout";
import Header from "@cloudscape-design/components/header";
import SpaceBetween from "@cloudscape-design/components/space-between";
import { useNavigate } from "react-router";

import askArt from "@assets/home-ask.svg";
import ingestionArt from "@assets/home-ingestion.svg";
import uploadArt from "@assets/home-upload.svg";
import usersArt from "@assets/home-users.svg";

import { type Screen, screensFor } from "../navigation";
import { useSession } from "../session";
import "./home.css";

export interface HomeButton {
  id: Screen["id"];
  title: string;
  line: string;
  art: string;
}

export const HOME_BUTTONS: HomeButton[] = [
  { id: "ask", title: "Ask", line: "Ask about your documents, with each answer's source", art: askArt },
  { id: "upload", title: "Upload", line: "Add a batch of PDFs and companion files", art: uploadArt },
  { id: "ingestion", title: "Ingestion history", line: "See every document and where it is in processing", art: ingestionArt },
  { id: "users", title: "Users", line: "Invite and manage your organization's users", art: usersArt },
];

/** The buttons a role sees: those whose screen is in its navigation. */
export function homeButtonsFor(role: string): HomeButton[] {
  const screens = new Map(screensFor(role).map((s) => [s.id, s]));
  return HOME_BUTTONS.filter((b) => screens.has(b.id));
}

export function Home() {
  const { me } = useSession();
  const navigate = useNavigate();
  const screens = new Map(screensFor(me.role).map((s) => [s.id, s]));
  const buttons = homeButtonsFor(me.role);
  return (
    <ContentLayout
      header={
        <div className="home-welcome" data-testid="home-welcome">
          <h1 className="home-welcome-title">Welcome, {me.user.name}</h1>
        </div>
      }
    >
      <Container header={<Header variant="h2">{me.tenant.name}</Header>}>
        <SpaceBetween size="l">
          <div className="home-buttons" data-testid="home-buttons">
            {buttons.map((b) => (
              <button
                key={b.id}
                type="button"
                className="home-button"
                onClick={() => void navigate(screens.get(b.id)?.path ?? "/")}
              >
                <img src={b.art} alt="" aria-hidden="true" className="home-button-art" />
                <span className="home-button-title">{b.title}</span>
                <span className="home-button-line">{b.line}</span>
              </button>
            ))}
          </div>
        </SpaceBetween>
      </Container>
    </ContentLayout>
  );
}
