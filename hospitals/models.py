from django.db import models
from core.models import UUIDTimeStampedModel


class PatientReference(UUIDTimeStampedModel):
    """
    Minimal de-identified encounter reference for coordination.
    Avoids EHR duplication; stores external encounter token only.
    """

    institution = models.ForeignKey(
        "institutions.Institution",
        on_delete=models.CASCADE,
        related_name="patient_references",
    )
    external_encounter_ref = models.CharField(max_length=120, db_index=True)
    deidentified_label = models.CharField(max_length=120, blank=True, default="")
    is_synthetic = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["institution", "external_encounter_ref"],
                name="unique_encounter_per_institution",
            )
        ]

    def __str__(self):
        return f"{self.external_encounter_ref} ({self.institution.name})"
