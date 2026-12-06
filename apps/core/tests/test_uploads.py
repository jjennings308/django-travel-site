"""Shared upload checks (standards-alignment S5): a size limit and "a PDF or a photo" judged by contents."""

import io

from django import forms
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase
from PIL import Image

from apps.core.uploads import MB, check_pdf_or_image, check_size


def png():
    buffer = io.BytesIO()
    Image.new("RGB", (4, 4), "white").save(buffer, "PNG")
    return SimpleUploadedFile("photo.png", buffer.getvalue(), content_type="image/png")


class UploadCheckTests(SimpleTestCase):
    def test_size_limit(self):
        big = SimpleUploadedFile("big.pdf", b"%PDF-" + b"0" * (2 * MB))
        with self.assertRaisesMessage(forms.ValidationError, "over 1 MB"):
            check_size(big, 1)
        self.assertIs(check_size(big, 3), big)

    def test_pdf_and_photo_pass(self):
        check_pdf_or_image(SimpleUploadedFile("letter.pdf", b"%PDF-1.7 ..."))
        check_pdf_or_image(png())

    def test_other_files_are_refused_whatever_their_name(self):
        with self.assertRaisesMessage(forms.ValidationError, "only a PDF or a photo"):
            check_pdf_or_image(SimpleUploadedFile("looks-like.pdf", b"#!/bin/sh\necho hi\n"))

    def test_a_stored_file_is_left_alone(self):
        self.assertIsNone(check_size(None, 1))
        self.assertEqual(check_pdf_or_image("stored/name.pdf"), "stored/name.pdf")
