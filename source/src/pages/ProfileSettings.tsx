import { AiSettingsPanel } from "../components/AiConsent";
import { useState } from "react";
import { TeamPanel } from "../components/TeamPanel";
import { PageTitle, PasswordField } from "../components/ui";
import { account, errorMessage, type Me } from "../lib/api";

const MAX_PHOTO_BYTES = 1024 * 1024;

// The profile photo is kept on this device until document storage arrives (Phase 4).
export function photoStorageKey(userId: string) {
  return `tradexa-user-photo-${userId}`;
}

export function ProfileSettings({ me, photo, onSaved, onPhotoChange }: {
  me: Me;
  photo: string;
  onSaved: (me: Me) => void;
  onPhotoChange: (photo: string) => void;
}) {
  const canEditCompany = me.permissions.includes("company:manage");
  const [firstName, setFirstName] = useState(me.first_name);
  const [lastName, setLastName] = useState(me.last_name);
  const [phone, setPhone] = useState(me.phone ?? "");
  const [company, setCompany] = useState(me.company.name ?? "");
  const [draftPhoto, setDraftPhoto] = useState(photo);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);
  const [saving, setSaving] = useState(false);
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [passwordError, setPasswordError] = useState("");
  const [passwordSaved, setPasswordSaved] = useState("");
  const [changingPassword, setChangingPassword] = useState(false);
  const initials = `${firstName} ${lastName}`.split(" ").filter(Boolean).slice(0, 2).map((part) => part[0]).join("").toUpperCase() || "TX";
  const changed = () => setSaved(false);

  const uploadPhoto = (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    if (!file.type.startsWith("image/")) {
      setError("Choose an image file.");
      return;
    }
    if (file.size > MAX_PHOTO_BYTES) {
      setError("The profile photo must be smaller than 1 MB.");
      return;
    }
    const reader = new FileReader();
    reader.onload = () => {
      if (typeof reader.result !== "string") {
        setError("The selected photo could not be loaded.");
        return;
      }
      setDraftPhoto(reader.result);
      setError("");
      setSaved(false);
    };
    reader.onerror = () => setError("The selected photo could not be loaded.");
    reader.readAsDataURL(file);
  };

  const saveProfile = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setSaving(true);
    setError("");
    try {
      let updated = await account.updateMe({ first_name: firstName.trim(), last_name: lastName.trim(), phone: phone.trim() || null });
      const companyName = company.trim();
      if (canEditCompany && companyName && companyName !== (me.company.name ?? "")) {
        updated = { ...updated, company: await account.updateCompany({ name: companyName }) };
      }
      try {
        if (draftPhoto) localStorage.setItem(photoStorageKey(me.id), draftPhoto);
        else localStorage.removeItem(photoStorageKey(me.id));
        onPhotoChange(draftPhoto);
      } catch {
        setError("Your details were saved, but this browser could not store the profile photo.");
      }
      onSaved(updated);
      setSaved(true);
    } catch (saveError) {
      setError(errorMessage(saveError, "Profile could not be saved."));
      setSaved(false);
    } finally {
      setSaving(false);
    }
  };

  const changePassword = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setChangingPassword(true);
    setPasswordError("");
    setPasswordSaved("");
    try {
      const result = await account.changePassword(currentPassword, newPassword);
      setPasswordSaved(result.message);
      setCurrentPassword("");
      setNewPassword("");
    } catch (changeError) {
      setPasswordError(errorMessage(changeError, "Password could not be changed."));
    } finally {
      setChangingPassword(false);
    }
  };

  return <>
    <PageTitle eyebrow="ACCOUNT" title="Profile settings" sub="Edit your account information and profile photo."/>
    <form className="profile-settings panel" onSubmit={saveProfile}>
      <div className="profile-settings-photo">
        {draftPhoto ? <img className="profile-photo-preview" src={draftPhoto} alt="Your profile"/> : <div className="profile-photo-preview profile-photo-placeholder">{initials}</div>}
        <div><strong>Profile photo</strong><p>JPG, PNG, or another image format · up to 1 MB · saved on this device</p><label className="secondary photo-upload">Choose photo<input type="file" accept="image/*" onChange={uploadPhoto}/></label></div>
      </div>
      <div className="profile-settings-fields">
        <label>First name<input value={firstName} autoComplete="given-name" maxLength={100} onChange={(event) => { setFirstName(event.target.value); changed(); }} required/></label>
        <label>Last name<input value={lastName} autoComplete="family-name" maxLength={100} onChange={(event) => { setLastName(event.target.value); changed(); }} required/></label>
        <label>Business email<input type="email" value={me.email} readOnly aria-readonly="true" title="Contact support to change your sign-in email."/></label>
        <label>Phone number<input type="tel" value={phone} autoComplete="tel" maxLength={40} onChange={(event) => { setPhone(event.target.value); changed(); }}/></label>
        <label>Business name<input value={company} maxLength={200} readOnly={!canEditCompany} title={canEditCompany ? undefined : "Only a company owner can change this."} onChange={(event) => { setCompany(event.target.value); changed(); }}/></label>
        <label>Account type<select value={me.role_label} disabled><option>{me.role_label}</option></select></label>
      </div>
      {error && <p className="auth-error" role="alert">{error}</p>}
      {saved && <p className="profile-saved" role="status">Profile updated.</p>}
      <div className="profile-settings-actions"><button className="primary" type="submit" disabled={saving}>{saving ? "Saving..." : "Save changes"}</button></div>
    </form>
    <form className="profile-settings panel profile-password" onSubmit={changePassword}>
      <div className="profile-settings-photo"><div><strong>Change password</strong><p>Changing your password signs you out on your other devices.</p></div></div>
      <div className="profile-settings-fields">
        <PasswordField label="Current password" autoComplete="current-password" value={currentPassword} onChange={setCurrentPassword}/>
        <PasswordField label="New password" placeholder="Minimum 8 characters" autoComplete="new-password" value={newPassword} onChange={setNewPassword} minLength={8}/>
      </div>
      {passwordError && <p className="auth-error" role="alert">{passwordError}</p>}
      {passwordSaved && <p className="profile-saved" role="status">{passwordSaved}</p>}
      <div className="profile-settings-actions"><button className="primary" type="submit" disabled={changingPassword}>{changingPassword ? "Changing..." : "Change password"}</button></div>
    </form>
    {me.permissions.includes("members:read") && <TeamPanel me={me}/>}
    <AiSettingsPanel/>
  </>;
}
