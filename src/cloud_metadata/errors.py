# Copyright (c) 2026 SUSE LLC. All rights reserved.
#
# This file is part of cloud-metadata. cloud-metadata provides one command
# and one Python API that return the same standard instance metadata on every
# supported public cloud.
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <http://www.gnu.org/licenses/>.

"""Exceptions raised by cloud-metadata."""


class CloudMetadataError(Exception):
    """Base class for all cloud-metadata errors."""


class ProviderNotDetected(CloudMetadataError):
    """No registered provider matches the current host, or the name is unknown."""


class KeyNotAvailable(CloudMetadataError):
    """The key is unmapped for the provider or has no value on this instance."""


class DocumentNotFound(CloudMetadataError, KeyError):
    """The provider has no document with that name.

    It is also a ``KeyError``, so code that catches ``KeyError`` keeps working.
    """

    def __str__(self) -> str:
        """Return the message without the quotes that ``KeyError`` adds."""
        return str(self.args[0]) if self.args else ""


class InvalidExpression(CloudMetadataError, ValueError):
    """The JMESPath expression is not valid.

    It is also a ``ValueError``, so code that catches ``ValueError`` keeps
    working.
    """


class InvalidIdentityRequest(CloudMetadataError, ValueError):
    """The identity name or one of its parameters is not valid.

    It is also a ``ValueError``, so code that catches ``ValueError`` keeps
    working.
    """


class InvalidApiVersion(CloudMetadataError, ValueError):
    """The API version is not valid, or the provider has no API versions.

    It is also a ``ValueError``, so code that catches ``ValueError`` keeps
    working.
    """


class InvalidPath(CloudMetadataError, ValueError):
    """The path for ``fetch`` is not a path on the metadata service.

    It is also a ``ValueError``, so code that catches ``ValueError`` keeps
    working.
    """


class MetadataUnavailable(CloudMetadataError):
    """The metadata service is unreachable, timed out or returned an error.

    Attributes:
        status: The HTTP status code if the service answered with one, else
            ``None`` (unreachable or timed out).
    """

    def __init__(self, message: str = "", *, status: int | None = None) -> None:
        """Store the message and the optional HTTP status."""
        super().__init__(message)
        self.status = status
