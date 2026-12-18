#!/bin/bash
# OrbixAPI - Complete Setup Script
# This script automates the entire setup process

set -e  # Exit on error

echo "🚀 OrbixAPI Setup Script"
echo "========================="
echo ""

# Colors for output
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m' # No Color

# Function to print colored output
print_success() {
    echo -e "${GREEN}✓ $1${NC}"
}

print_warning() {
    echo -e "${YELLOW}⚠ $1${NC}"
}

print_error() {
    echo -e "${RED}✗ $1${NC}"
}

# Check if Python is installed
echo "Checking Python installation..."
if ! command -v python &> /dev/null; then
    print_error "Python 3 is not installed. Please install Python 3.9 or higher."
    exit 1
fi

PYTHON_VERSION=$(python --version | cut -d' ' -f2 | cut -d'.' -f1,2)
print_success "Python $PYTHON_VERSION found"

# Check if PostgreSQL is installed
echo ""
echo "Checking PostgreSQL installation..."
if ! command -v psql &> /dev/null; then
    print_error "PostgreSQL is not installed. Please install PostgreSQL 12 or higher."
    exit 1
fi

PG_VERSION=$(psql --version | cut -d' ' -f3 | cut -d'.' -f1)
print_success "PostgreSQL $PG_VERSION found"

# Create virtual environment
echo ""
echo "Creating virtual environment..."
if [ -d "venv" ]; then
    print_warning "Virtual environment already exists, skipping..."
else
    python -m venv venv
    print_success "Virtual environment created"
fi

# Activate virtual environment
echo ""
echo "Activating virtual environment..."
source venv/bin/activate
print_success "Virtual environment activated"

# Upgrade pip
echo ""
echo "Upgrading pip..."
pip install --upgrade pip --quiet
print_success "Pip upgraded"

# Install dependencies
echo ""
echo "Installing Python dependencies..."
if [ -f "requirements.txt" ]; then
    pip install -r requirements.txt --quiet
    print_success "Dependencies installed"
else
    print_error "requirements.txt not found!"
    exit 1
fi

# Create .env file if it doesn't exist
echo ""
echo "Setting up environment configuration..."
if [ -f ".env" ]; then
    print_warning ".env file already exists, skipping..."
else
    if [ -f ".env.example" ]; then
        cp .env.example .env
        print_success ".env file created from .env.example"
        print_warning "Please edit .env file and update the database password and secret keys!"
    else
        print_error ".env.example not found!"
        exit 1
    fi
fi

# Generate secure keys for .env
echo ""
echo "Generating secure keys..."
SESSION_KEY=$(python -c "import secrets; print(secrets.token_urlsafe(32))")
ENCRYPTION_KEY=$(python -c "import secrets; print(secrets.token_urlsafe(32))")

print_success "SESSION_SECRET_KEY: $SESSION_KEY"
print_success "DB_ENCRYPTION_KEY: $ENCRYPTION_KEY"
print_warning "Please add these to your .env file!"

# Database setup
echo ""
echo "Setting up database..."
read -p "Enter PostgreSQL database name (default: orbixapi_db): " DB_NAME
DB_NAME=${DB_NAME:-orbixapi_db}

read -p "Enter PostgreSQL username (default: postgres): " DB_USER
DB_USER=${DB_USER:-postgres}

read -sp "Enter PostgreSQL password: " DB_PASSWORD
echo ""

# Test PostgreSQL connection
echo ""
echo "Testing PostgreSQL connection..."
export PGPASSWORD=$DB_PASSWORD
if psql -U $DB_USER -h localhost -c "SELECT 1" > /dev/null 2>&1; then
    print_success "PostgreSQL connection successful"
else
    print_error "Could not connect to PostgreSQL. Please check your credentials."
    exit 1
fi

# Create database
echo ""
echo "Creating database..."
if psql -U $DB_USER -h localhost -lqt | cut -d \| -f 1 | grep -qw $DB_NAME; then
    print_warning "Database $DB_NAME already exists"
else
    createdb -U $DB_USER -h localhost $DB_NAME
    print_success "Database $DB_NAME created"
fi

# Run schema
echo ""
echo "Creating database schema..."
if [ -f "schema.sql" ]; then
    psql -U $DB_USER -h localhost -d $DB_NAME -f schema.sql > /dev/null 2>&1
    print_success "Database schema created"
else
    print_error "schema.sql not found!"
    exit 1
fi

# Update .env file with database credentials
echo ""
echo "Updating .env file with database credentials..."
sed -i.bak "s/PLATFORM_DB_NAME=.*/PLATFORM_DB_NAME=$DB_NAME/" .env
sed -i.bak "s/PLATFORM_DB_USER=.*/PLATFORM_DB_USER=$DB_USER/" .env
sed -i.bak "s/PLATFORM_DB_PASSWORD=.*/PLATFORM_DB_PASSWORD=$DB_PASSWORD/" .env
rm .env.bak 2>/dev/null || true
print_success ".env file updated"

# Create logs directory
echo ""
echo "Creating logs directory..."
mkdir -p logs
touch logs/.gitkeep
print_success "Logs directory created"

# Test configuration
echo ""
echo "Testing configuration..."
if python -c "from app.core.config import settings; print(f'Database URL: {settings.database_url}')" > /dev/null 2>&1; then
    print_success "Configuration test passed"
else
    print_error "Configuration test failed!"
    exit 1
fi

# Test database connection
echo ""
echo "Testing database connection..."
if python -c "from app.core.engine import get_platform_engine; engine = get_platform_engine(); conn = engine.connect(); conn.close(); print('Success')" > /dev/null 2>&1; then
    print_success "Database connection test passed"
else
    print_error "Database connection test failed!"
    exit 1
fi

# Summary
echo ""
echo "========================="
echo "🎉 Setup Complete!"
echo "========================="
echo ""
echo "Next steps:"
echo "1. Edit .env file and update SECRET_KEY values with the generated keys above"
echo "2. Run the application:"
echo "   source venv/bin/activate"
echo "   uvicorn app.main:app --reload --host 0.0.0.0 --port 8000"
echo ""
echo "3. Test admin login:"
echo "   Email: admin@orbixapi.com"
echo "   Password: Test123456"
echo ""
echo "4. Access Swagger docs:"
echo "   http://localhost:8000/docs"
echo ""
print_success "Happy coding! 🚀"