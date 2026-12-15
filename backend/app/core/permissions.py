"""Roles and what each role may do.

Roles are fixed in code; ``company_members.role`` stores which one a person has in a company.
A C&F reviewer gets no importer data from their role. Access to a specific shipment's documents
will come only from a review access grant (Phase 8).
"""

import enum

from app.models.identity import CompanyKind, MemberRole


class Permission(enum.StrEnum):
    PROFILE_MANAGE = "profile:manage"
    COMPANY_READ = "company:read"
    COMPANY_MANAGE = "company:manage"
    MEMBERS_READ = "members:read"
    MEMBERS_MANAGE = "members:manage"
    TRADE_READ = "trade:read"
    TRADE_WRITE = "trade:write"
    CLEARANCE_RELEASE = "clearance:release"
    REVIEW_ASSIGNED = "review:assigned"
    PLATFORM_ADMIN = "platform:admin"


ROLE_PERMISSIONS: dict[MemberRole, frozenset[Permission]] = {
    MemberRole.IMPORTER_OWNER: frozenset(
        {
            Permission.PROFILE_MANAGE,
            Permission.COMPANY_READ,
            Permission.COMPANY_MANAGE,
            Permission.MEMBERS_READ,
            Permission.MEMBERS_MANAGE,
            Permission.TRADE_READ,
            Permission.TRADE_WRITE,
            # Recording the customs release completes C&F clearance, so only the owner may do it.
            Permission.CLEARANCE_RELEASE,
        }
    ),
    MemberRole.IMPORTER_STAFF: frozenset(
        {
            Permission.PROFILE_MANAGE,
            Permission.COMPANY_READ,
            Permission.MEMBERS_READ,
            Permission.TRADE_READ,
            Permission.TRADE_WRITE,
        }
    ),
    MemberRole.CNF_REVIEWER: frozenset(
        {Permission.PROFILE_MANAGE, Permission.COMPANY_READ, Permission.REVIEW_ASSIGNED}
    ),
    MemberRole.PLATFORM_ADMIN: frozenset(
        {Permission.PROFILE_MANAGE, Permission.COMPANY_READ, Permission.PLATFORM_ADMIN}
    ),
}

# Which roles may exist inside which kind of company.
ROLES_BY_COMPANY_KIND: dict[CompanyKind, frozenset[MemberRole]] = {
    CompanyKind.IMPORTER: frozenset({MemberRole.IMPORTER_OWNER, MemberRole.IMPORTER_STAFF}),
    CompanyKind.CNF: frozenset({MemberRole.CNF_REVIEWER}),
    CompanyKind.PLATFORM: frozenset({MemberRole.PLATFORM_ADMIN}),
    CompanyKind.EXPORTER: frozenset(),
}

# Roles an importer owner may invite into their own company.
OWNER_INVITABLE_ROLES = frozenset({MemberRole.IMPORTER_STAFF, MemberRole.IMPORTER_OWNER})

# Label the existing frontend uses for each role.
ROLE_LABELS: dict[MemberRole, str] = {
    MemberRole.IMPORTER_OWNER: "Importer",
    MemberRole.IMPORTER_STAFF: "Importer",
    MemberRole.CNF_REVIEWER: "C&F Agent",
    MemberRole.PLATFORM_ADMIN: "Administrator",
}


def permissions_for(role: MemberRole) -> frozenset[Permission]:
    return ROLE_PERMISSIONS[role]
