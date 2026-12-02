"""Views for managing HR contacts and calls."""
from django.contrib import messages
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST, require_http_methods

from ..forms import HRCallForm, HRContactForm
from ..models import HRCall, HRContact, Interview
from ..permissions import admin_required, student_required


@student_required
@require_GET
def student_hr_contacts(request):
    """Display student's HR contacts with two tabs: Calls and Interview Contacts."""
    contacts = request.user.hr_contacts.all()
    calls = HRCall.objects.filter(student=request.user).select_related("hr_contact").order_by("-call_date")
    
    return render(request, "tracker/student/hr_contacts.html", {
        "hr_contacts": contacts,
        "hr_calls": calls,
    })


@student_required
@require_http_methods(["GET", "POST"])
def student_add_hr_contact(request):
    """Add a new HR contact."""
    if request.method == "POST":
        form = HRContactForm(request.POST)
        if form.is_valid():
            contact = form.save(commit=False)
            contact.student = request.user
            contact.save()
            messages.success(request, f"HR contact '{contact.name}' added successfully.")
            return redirect("student_hr_contacts")
    else:
        form = HRContactForm()
    
    return render(request, "tracker/student/hr_contact_form.html", {"form": form})


@student_required
@require_http_methods(["GET", "POST"])
def student_edit_hr_contact(request, pk):
    """Edit an existing HR contact."""
    contact = get_object_or_404(HRContact, pk=pk, student=request.user)
    
    if request.method == "POST":
        form = HRContactForm(request.POST, instance=contact)
        if form.is_valid():
            form.save()
            messages.success(request, f"HR contact '{contact.name}' updated successfully.")
            return redirect("student_hr_contacts")
    else:
        form = HRContactForm(instance=contact)
    
    return render(request, "tracker/student/hr_contact_form.html", {"form": form})


@student_required
@require_POST
def student_delete_hr_contact(request, pk):
    """Delete an HR contact."""
    contact = get_object_or_404(HRContact, pk=pk, student=request.user)
    contact_name = contact.name
    contact.delete()
    messages.success(request, f"HR contact '{contact_name}' deleted successfully.")
    return redirect("student_hr_contacts")


@student_required
@require_http_methods(["GET", "POST"])
def student_add_hr_call(request):
    """Log a call with an HR contact."""
    if request.method == "POST":
        form = HRCallForm(request.POST)
        if form.is_valid():
            call = form.save(commit=False)
            call.student = request.user
            call.save()
            messages.success(request, "Call logged successfully.")
            return redirect("student_hr_contacts")
    else:
        # Pre-populate hr_contact field if passed as query parameter
        initial = {}
        hr_contact_id = request.GET.get("hr_contact")
        if hr_contact_id:
            try:
                hr_contact = HRContact.objects.get(pk=hr_contact_id, student=request.user)
                initial["hr_contact"] = hr_contact
            except HRContact.DoesNotExist:
                pass
        
        form = HRCallForm(initial=initial)
    
    return render(request, "tracker/student/hr_call_form.html", {"form": form})


@student_required
@require_http_methods(["GET", "POST"])
def student_edit_hr_call(request, pk):
    """Edit a call record."""
    call = get_object_or_404(HRCall, pk=pk, student=request.user)
    
    if request.method == "POST":
        form = HRCallForm(request.POST, instance=call)
        if form.is_valid():
            form.save()
            messages.success(request, "Call updated successfully.")
            return redirect("student_hr_contacts")
    else:
        form = HRCallForm(instance=call)
    
    return render(request, "tracker/student/hr_call_form.html", {"form": form})


@student_required
@require_POST
def student_delete_hr_call(request, pk):
    """Delete a call record."""
    call = get_object_or_404(HRCall, pk=pk, student=request.user)
    call.delete()
    messages.success(request, "Call deleted successfully.")
    return redirect("student_hr_contacts")


@admin_required
@require_GET
def admin_student_hr_contacts(request, student_id):
    """View a student's HR contacts - admin view."""
    student = get_object_or_404(request.user.__class__, pk=student_id, is_student=True)
    contacts = student.hr_contacts.all()
    calls = HRCall.objects.filter(student=student).select_related("hr_contact").order_by("-call_date")
    
    return render(request, "tracker/admin/student_hr_contacts.html", {
        "student": student,
        "hr_contacts": contacts,
        "hr_calls": calls,
    })


@admin_required
@require_POST
def admin_populate_hr_contact(request, student_id):
    """Admin populates HR contact from interview scheduling form."""
    student = get_object_or_404(request.user.__class__, pk=student_id, is_student=True)
    
    name = request.POST.get("hr_name", "").strip()
    mobile = request.POST.get("hr_contact_number", "").strip()
    email = request.POST.get("hr_email", "").strip()
    company = request.POST.get("company_name", "").strip()
    interview_id = request.POST.get("interview_id")
    
    if not all([name, mobile, company]):
        return JsonResponse({"errors": "HR name, mobile number, and company are required."}, status=400)
    
    interview = None
    if interview_id:
        try:
            interview = Interview.objects.get(pk=interview_id, student=student)
        except Interview.DoesNotExist:
            pass
    
    contact, created = HRContact.objects.get_or_create(
        student=student,
        name=name,
        mobile_number=mobile,
        defaults={
            "email": email,
            "company": company,
            "interview": interview,
        }
    )
    
    if not created and interview:
        contact.interview = interview
        contact.save(update_fields=["interview"])
    
    messages.success(request, f"HR contact '{name}' has been added to the student's HR contacts.")
    
    return JsonResponse({
        "status": "success",
        "contact_id": contact.pk,
        "contact_name": contact.name,
    })


